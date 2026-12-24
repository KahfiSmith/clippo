"""Optional local transcription and authorized YouTube reference metadata."""

import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .contracts import JobView
from .db import Asset, Job, Source
from .media import MediaError, run_media
from .transcript_store import save_version
from .transcripts import ParsedTranscript, Segment, Word, parse_transcript


class ReferenceInput(BaseModel):
    url: str = Field(min_length=1, max_length=500)


class ReferenceView(BaseModel):
    video_id: str
    title: str | None = None
    duration: str | None = None
    metadata: str
    replay: str = "Unavailable through the configured provider."
    media: str = "Import an authorized local recording."
    captions: str = "Import an authorized transcript."


def youtube_id(url):
    try:
        part = urlsplit(url)
        if part.scheme != "https" or part.username or part.password or part.port is not None:
            return None
        host = part.hostname
        segments = part.path.strip("/").split("/")
        if host == "youtu.be" and len(segments) == 1:
            candidate = segments[0]
        elif host in {"www.youtube.com", "youtube.com", "m.youtube.com"}:
            if part.path == "/watch":
                candidate = parse_qs(part.query).get("v", [""])[0]
            elif len(segments) == 2 and segments[0] in ("live", "shorts"):
                candidate = segments[1]
            else:
                return None
        else:
            return None
    except ValueError:
        return None
    return candidate if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate) else None


def model_directory():
    configured = os.environ.get("CLIPPO_ASR_MODEL", "")
    if not configured or importlib.util.find_spec("faster_whisper") is None:
        return None
    path = Path(configured).resolve()
    if not path.is_dir() or not all(
        (path / name).is_file() for name in ("model.bin", "tokenizer.json", "config.json")
    ):
        return None
    return path


def register(api, engine):
    from .api import ApiError, ready_source_duration, required

    @api.post("/references/youtube", response_model=ReferenceView)
    def inspect_reference(values: ReferenceInput):
        id = youtube_id(values.url)
        if id is None:
            raise ApiError(422, "invalid_reference", "Enter a valid HTTPS YouTube video reference.")
        key = os.environ.get("CLIPPO_YOUTUBE_API_KEY")
        if not key:
            return ReferenceView(video_id=id, metadata="Configure a YouTube Data API key to enable metadata.")
        query = urlencode({"id": id, "part": "snippet,contentDetails", "key": key})
        try:
            with urlopen(Request(f"https://www.googleapis.com/youtube/v3/videos?{query}"), timeout=5) as response:
                item = json.loads(response.read(128 * 1024)).get("items", [])[0]
        except (URLError, OSError, ValueError, IndexError, TypeError):
            return ReferenceView(video_id=id, metadata="The authorized metadata provider did not return this video.")
        return ReferenceView(video_id=id, metadata="Available", title=item["snippet"]["title"],
                             duration=item["contentDetails"]["duration"])

    @api.get("/providers/asr")
    def asr_status():
        directory = model_directory()
        return {"available": directory is not None, "model": directory.name if directory else None}

    @api.post("/sources/{id}/transcribe", response_model=JobView, status_code=202)
    def enqueue_transcription(id: str):
        directory = model_directory()
        if directory is None:
            raise ApiError(409, "asr_unavailable", "Configure the local ASR model before requesting transcription.")
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            source = required(db, Source, id)
            ready_source_duration(source)
            if not source.metadata_json.get("has_audio"):
                raise ApiError(422, "audio_missing", "The source has no audio stream to transcribe.")
            previous = db.scalar(select(Job).filter_by(source_id=id, kind="transcribe")
                                 .where(Job.state.in_(("queued", "running", "succeeded")))
                                 .order_by(Job.created_at.desc()).limit(1))
            if previous:
                return JobView.model_validate(previous)
            job = Job(source_id=id, kind="transcribe")
            db.add(job)
            db.flush()
            return JobView.model_validate(job)


def process_transcription(engine, settings, claim, update_lease, require_lease):
    directory = model_directory()
    if directory is None:
        raise MediaError("Install the ASR extra and configure a complete local Whisper model.")
    with Session(engine) as db:
        source = db.get(Source, claim.source_id)
        digest = db.get(Asset, source.original_id).sha256
        duration = source.metadata_json["duration_ms"]
    path = settings.media_path("sources", claim.source_id, ".upload")
    update_lease(engine, claim, stage="transcribing")

    def heartbeat():
        update_lease(engine, claim)

    try:
        result = run_media(
            [sys.executable, "-m", "clippo.asr_engine", str(path), str(directory), str(duration)],
            heartbeat, max(300, min(21_600, duration // 1000 * 15)),
        )
        parsed = parse_transcript(result, "json", duration)
    except (MediaError, ValueError) as exc:
        raise MediaError("Local speech recognition failed or found no usable speech.") from exc
    estimated = ParsedTranscript(
        tuple(Segment(cue.text, cue.start_ms, cue.end_ms,
                      tuple(Word(word.text, word.start_ms, word.end_ms, "estimated") for word in cue.words))
              for cue in parsed.segments), parsed.word_count, parsed.word_count, parsed.has_overlaps
    )
    identity = hashlib.sha256(f"offline-asr-v1:{digest}:{directory.name}".encode()).hexdigest()
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        job = require_lease(db, claim)
        save_version(db, claim.source_id, "Offline transcription", "json", identity, "", estimated)
        job.state, job.stage = "succeeded", "ready"
        job.lease_token = job.lease_until = None

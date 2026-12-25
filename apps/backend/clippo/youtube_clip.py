"""Download a permitted YouTube segment with yt-dlp and render it through Clippo."""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .captions import CaptionStyle, Painter, Word, atlas, project_words
from .db import Asset, Export, Job, Source
from .editor_render import render
from .library_fonts import get_font, library_path
from .media import MediaError, probe, run_media, validate_output
from .providers import asr_available, resolve_model
from .transcripts import parse_transcript

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MAX_SEGMENT_MS = 10 * 60 * 1000
PRIMARY_FORMAT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b"
FALLBACK_FORMAT = "bv*+ba/b"


def yt_dlp_path() -> str | None:
    return shutil.which("yt-dlp")


def download_command(binary: str, video_id: str, start_ms: int, end_ms: int, output: Path, fmt: str) -> list[str]:
    start_s = f"{start_ms / 1000:.3f}"
    end_s = f"{end_ms / 1000:.3f}"
    js_flags = ["--js-runtimes", "node"] if shutil.which("node") else []
    return [
        binary,
        "--no-playlist",
        "--no-cookies-from-browser",
        "--force-ipv4",
        "--quiet",
        "--no-warnings",
        *js_flags,
        "--remote-components", "ejs:github",
        "--download-sections", f"*{start_s}-{end_s}",
        "--merge-output-format", "mp4",
        "-f", fmt,
        "-o", str(output),
        f"https://www.youtube.com/watch?v={video_id}",
    ]


def download_segment(
    video_id: str, start_ms: int, end_ms: int, output: Path, heartbeat, *, binary: str | None = None,
) -> Path:
    if not VIDEO_ID.fullmatch(video_id):
        raise MediaError("Invalid YouTube video ID.")
    if not 0 <= start_ms < end_ms or end_ms - start_ms > MAX_SEGMENT_MS:
        raise MediaError("Choose a segment up to 10 minutes long.")
    executable = binary or yt_dlp_path()
    if not executable:
        raise MediaError("Install yt-dlp on PATH to download YouTube clip segments.")

    duration_ms = end_ms - start_ms
    timeout = max(180, min(1800, duration_ms // 1000 * 10))
    for index, fmt in enumerate((PRIMARY_FORMAT, FALLBACK_FORMAT)):
        output.unlink(missing_ok=True)
        cmd = download_command(executable, video_id, start_ms, end_ms, output, fmt)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            try:
                import time
                deadline = time.monotonic() + timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise MediaError("Downloading the YouTube segment exceeded the time limit.")
                    try:
                        _, stderr = proc.communicate(timeout=min(4, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        heartbeat()
            finally:
                if proc.poll() is None:
                    import os
                    import signal
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
        except FileNotFoundError as exc:
            raise MediaError("Install yt-dlp on PATH to download YouTube clip segments.") from exc

        if proc.returncode == 0 and output.is_file() and output.stat().st_size > 0:
            return output

        detail = (stderr or b"").decode("utf-8", errors="replace").strip()
        if index == 0 and "Requested format is not available" in detail:
            continue
        lower = detail.lower()
        if "403 forbidden" in lower:
            raise MediaError("YouTube returned 403 Forbidden. Update yt-dlp to the latest version and try again.")
        if any(marker in lower for marker in (
            "sign in", "age", "private", "members-only", "drm", "unavailable", "blocked",
        )):
            raise MediaError("This YouTube video is unavailable or restricted without sign-in.")
        raise MediaError("Could not download this YouTube segment. Check the URL and network connection.")

    raise MediaError("No downloadable format was found for this YouTube segment.")


def process_youtube_clip(engine, settings, claim, update_lease, require_lease) -> None:
    from .worker import file_hash

    stage = settings.media_path("temp", claim.token)
    final = settings.media_path("exports", claim.token)
    moved = False
    committed = False

    def heartbeat() -> None:
        update_lease(engine, claim)

    def report(percent: int) -> None:
        update_lease(engine, claim, progress_percent=45 + percent * 54 // 100)

    try:
        with Session(engine) as db:
            source = db.get(Source, claim.source_id)
            job = db.get(Job, claim.job_id)
            item = db.scalars(select(Export).where(Export.job_id == claim.job_id)).one()
            if source is None or job is None or not job.config:
                raise MediaError("The YouTube clip job configuration is missing.")
            config = dict(job.config)
            document = item.document
            resolution = item.resolution
            caption_options = config.get("captions")
            font_asset = None
            if caption_options and caption_options.get("font_id"):
                font_asset = get_font(db, caption_options["font_id"])
                if font_asset is None:
                    raise MediaError("The selected subtitle font is no longer available.")

        video_id = config["video_id"]
        start_ms = int(config["start_ms"])
        end_ms = int(config["end_ms"])
        expected_ms = end_ms - start_ms
        settings.require_space(expected_ms * 2600 + 16 * 1024**2)

        with TemporaryDirectory(prefix="yt-clip-", dir=settings.root / "temp") as folder:
            downloaded = Path(folder) / "segment.mp4"
            update_lease(engine, claim, stage="downloading", progress_percent=5)
            download_segment(video_id, start_ms, end_ms, downloaded, heartbeat)

            update_lease(engine, claim, stage="probing", progress_percent=20)
            facts = probe(downloaded, heartbeat)
            actual_duration_ms = facts.duration_ms
            if actual_duration_ms < 100:
                raise MediaError("The downloaded segment is too short to export.")

            paths = {}
            font_path = None
            if font_asset is not None:
                candidate = library_path(settings, font_asset)
                if not candidate.is_file() or file_hash(candidate, heartbeat) != font_asset.sha256:
                    raise MediaError("The selected subtitle font is missing or has changed.")
                paths[font_asset.id] = candidate
                font_path = candidate

            track = None
            if caption_options:
                words: list[Word] = []
                transcript_id = caption_options.get("transcript_id")
                style = CaptionStyle(
                    transcript_id=transcript_id or "segment",
                    font_id=caption_options.get("font_id"),
                    effect=caption_options.get("effect", "static"),
                    fill=caption_options.get("fill", "#FFFFFF"),
                    active=caption_options.get("active", "#F9DE68"),
                    stroke=caption_options.get("stroke", "#101116"),
                    stroke_width=caption_options.get("stroke_width"),
                    size=caption_options.get("size", 56),
                    background_opacity=caption_options.get("background_opacity", 0),
                    y=caption_options.get("y", .78),
                    max_words=caption_options.get("max_words", 5),
                    offset_ms=caption_options.get("offset_ms", 0),
                )
                if transcript_id:
                    with Session(engine) as db:
                        words = project_words(db, style, claim.source_id, start_ms, start_ms + actual_duration_ms)
                elif facts.has_audio:
                    if not asr_available():
                        raise MediaError("Install faster-whisper (the ASR extra) to generate automatic subtitles.")
                    try:
                        model_name, local_dir = resolve_model(caption_options.get("whisper_model"))
                    except ValueError as exc:
                        raise MediaError(str(exc)) from exc
                    target = str(local_dir) if local_dir is not None else model_name
                    min_timeout = 300 if local_dir is not None else 900
                    update_lease(engine, claim, stage="transcribing", progress_percent=30)
                    try:
                        raw = run_media(
                            [sys.executable, "-m", "clippo.asr_engine", str(downloaded), target, str(actual_duration_ms)],
                            heartbeat, max(min_timeout, min(21_600, actual_duration_ms // 1000 * 15)),
                        )
                        parsed = parse_transcript(raw, "json", actual_duration_ms)
                    except (MediaError, ValueError) as exc:
                        raise MediaError("Local speech recognition failed or found no usable speech.") from exc
                    for cue in parsed.segments:
                        for token in cue.words:
                            if token.start_ms < token.end_ms:
                                words.append(Word(token.text, token.start_ms, token.end_ms))

                if words:
                    def track(directory, width, height):
                        painter = Painter(words, style, width, height, font_path)
                        return atlas(painter, actual_duration_ms, directory, heartbeat)

            crop_x_expr = None
            tracking_layout = config.get("layout")
            if tracking_layout in ("auto", "person"):
                from .speaker_track import crop_x_expression, track_reframe

                update_lease(engine, claim, stage="tracking", progress_percent=40)
                segments = track_reframe(
                    downloaded, 0, actual_duration_ms, settings.root, heartbeat,
                    fallback_x=document["layers"][0].get("anchor_x", .5),
                    visual_only=tracking_layout == "person",
                )
                crop_x_expr = crop_x_expression(segments)

            update_lease(engine, claim, stage="encoding", progress_percent=45)
            render(
                downloaded, stage, heartbeat, 0, actual_duration_ms, document, paths,
                track, resolution, report=report, crop_x_expr=crop_x_expr,
            )

        update_lease(engine, claim, stage="verifying")
        validate_output(stage, heartbeat, facts, actual_duration_ms)
        output_asset = Asset(id=claim.token, kind="exports", bytes=stage.stat().st_size)

        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            job = require_lease(db, claim)
            db.add(output_asset)
            db.flush()
            item = db.scalars(select(Export).where(Export.job_id == job.id)).one()
            item.asset_id = output_asset.id
            stage.rename(final)
            moved = True
            job.state, job.stage = "succeeded", "ready"
            job.progress_percent = 100
            job.lease_token = job.lease_until = None
            export_name = item.name
        committed = True
        from .export_dir import auto_save_export
        auto_save_export(settings.root, final, export_name)
    finally:
        stage.unlink(missing_ok=True)
        if moved and not committed:
            final.unlink(missing_ok=True)

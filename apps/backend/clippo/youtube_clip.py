"""Download a permitted YouTube segment with yt-dlp and render it through Clippo."""

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .asr_engine import asr_command
from .captions import CaptionStyle, Painter, atlas, project_words
from .db import Asset, Clip, Export, Job, Source, YouTubeClipMedia, YouTubeSource, new_id
from .editor_render import render
from .library_fonts import get_font, library_path
from .media import MediaError, MediaFacts, probe, run_media, validate_output
from .providers import asr_available, resolve_model
from .storage import StorageError
from .transcripts import parse_transcript
from .youtube_subtitles import caption_cues, timed_words

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MAX_SEGMENT_MS = 10 * 60 * 1000
PRIMARY_FORMAT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b"
HLS_FORMAT = "bv[height<=1080][protocol^=m3u8]+ba[protocol^=m3u8]/b[height<=1080][protocol^=m3u8]"

log = logging.getLogger(__name__)
DOWNLOAD_ERRORS = {
    "restricted": "This YouTube video is unavailable or requires sign-in. Use an accessible video or import an authorized local MP4.",
    "tool": "The YouTube downloader could not start. Check the installed yt-dlp and FFmpeg versions.",
    "rate_limit": "YouTube is rate limiting downloads. Wait a few minutes before retrying.",
    "forbidden": "YouTube rejected access to the selected streams (HTTP 403). Retry later or import an authorized local MP4.",
    "network": "The downloader could not reach the YouTube media stream. Check your network and retry.",
    "format": "No suitable format was available for this YouTube segment.",
    "ffmpeg": "FFmpeg could not download or cut the selected YouTube streams. Try another timestamp or import an authorized local MP4.",
    "output": "The downloader returned no media for this range. Check the timestamps and retry.",
    "invalid_media": "YouTube returned a segment with unreadable video data. Retry this export or import an authorized local MP4.",
    "unknown": "The YouTube downloader failed for this range. Try another timestamp or check the worker log.",
}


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


def _download_failure(stderr: bytes, returncode: int) -> str:
    detail = stderr.decode("utf-8", errors="replace").lower()
    if any(marker in detail for marker in (
        "sign in", "sign-in", "login required", "age-restricted", "private video",
        "members-only", "join this channel", "drm protected", "drm-protected",
        "video unavailable", "not available in your country", "not available in your region",
    )):
        return "restricted"
    if any(marker in detail for marker in (
        "ffmpeg not found", "ffmpeg is not installed", "no such option:", "unrecognized option",
    )):
        return "tool"
    if re.search(r"(?:http(?: error)? 429|429 too many requests|too many requests)", detail):
        return "rate_limit"
    if re.search(r"(?:http(?: error)? 403|403 forbidden)", detail):
        return "forbidden"
    if any(marker in detail for marker in (
        "timed out", "connection refused", "connection reset", "unable to resolve", "name resolution",
        "could not resolve", "network is unreachable", "certificate verify failed",
    )):
        return "network"
    if any(marker in detail for marker in ("requested format is not available", "no video formats found")):
        return "format"
    if "ffmpeg exited" in detail:
        return "ffmpeg"
    return "output" if returncode == 0 else "unknown"


def _run_download(cmd: list[str], deadline: float, heartbeat) -> tuple[int, bytes]:
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise MediaError("Install yt-dlp on PATH to download YouTube clip segments.") from exc
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MediaError("Downloading the YouTube segment exceeded the time limit.")
            try:
                _, stderr = proc.communicate(timeout=min(4, remaining))
                return proc.returncode, stderr
            except subprocess.TimeoutExpired:
                heartbeat()
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()


def download_segment(
    video_id: str, start_ms: int, end_ms: int, output: Path, heartbeat, *, binary: str | None = None,
) -> MediaFacts:
    if not VIDEO_ID.fullmatch(video_id):
        raise MediaError("Invalid YouTube video ID.")
    if not 0 <= start_ms < end_ms or end_ms - start_ms > MAX_SEGMENT_MS:
        raise MediaError("Choose a segment up to 10 minutes long.")
    executable = binary or yt_dlp_path()
    if not executable:
        raise MediaError("Install yt-dlp on PATH to download YouTube clip segments.")

    duration_ms = end_ms - start_ms
    deadline = time.monotonic() + max(180, min(1800, duration_ms // 1000 * 10))
    failures = []
    for attempt, fmt in enumerate((PRIMARY_FORMAT, HLS_FORMAT), start=1):
        heartbeat()
        # Keep partial files from one attempt out of the next downloader invocation.
        with TemporaryDirectory(prefix="download-", dir=output.parent) as folder:
            candidate = Path(folder) / output.name
            cmd = download_command(executable, video_id, start_ms, end_ms, candidate, fmt)
            returncode, stderr = _run_download(cmd, deadline, heartbeat)
            failure = _download_failure(stderr, returncode)
            if returncode == 0 and candidate.is_file() and candidate.stat().st_size > 0:
                try:
                    facts = probe(candidate, heartbeat)
                except MediaError:
                    failure = "invalid_media"
                else:
                    if facts.duration_ms >= 100:
                        candidate.replace(output)
                        return facts
                    failure = "invalid_media"

        log.info("YouTube segment download attempt %d failed (%s, exit code %d)", attempt, failure, returncode)
        if failure in ("restricted", "tool", "rate_limit"):
            raise MediaError(DOWNLOAD_ERRORS[failure])
        failures.append(failure)

    # A missing fallback format should not hide the failure of the original transfer.
    failure = failures[0] if failures[-1] == "format" else failures[-1]
    raise MediaError(DOWNLOAD_ERRORS[failure])


def reuse_segment(engine, settings, video_id, start_ms, end_ms, output: Path, heartbeat) -> MediaFacts | None:
    from .worker import file_hash

    with Session(engine) as db:
        asset = db.scalar(select(Asset).select_from(YouTubeSource)
                          .join(Clip, Clip.source_id == YouTubeSource.source_id)
                          .join(YouTubeClipMedia, YouTubeClipMedia.clip_id == Clip.id)
                          .join(Asset, Asset.id == YouTubeClipMedia.asset_id)
                          .join(Export, Export.clip_id == Clip.id)
                          .join(Job, Job.id == Export.job_id)
                          .where(YouTubeSource.video_id == video_id, Export.start_ms == start_ms,
                                 Export.end_ms == end_ms, Job.kind == "youtube_clip", Job.state == "succeeded",
                                 Asset.kind == "segments")
                          .order_by(Export.created_at.desc()).limit(1))
    if asset is None:
        return None

    try:
        source = settings.media_path(asset.kind, asset.id)
        # Give this job its own link before reading. Purging the original project can then unlink its copy safely.
        os.link(source, output)
        if file_hash(output, heartbeat) == asset.sha256:
            facts = probe(output, heartbeat)
            if facts.duration_ms >= 100:
                return facts
    except (OSError, StorageError, MediaError):
        log.info("Saved YouTube segment is unavailable or invalid. Trying the download.")
    output.unlink(missing_ok=True)
    return None


def process_youtube_clip(engine, settings, claim, update_lease, require_lease) -> None:
    from .worker import file_hash

    stage = settings.media_path("temp", claim.token)
    final = settings.media_path("exports", claim.token)
    saved_segment = None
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
            cached = db.get(YouTubeClipMedia, item.clip_id) if "subtitle_parent_id" in config else None
            cached_asset = db.get(Asset, cached.asset_id) if cached is not None else None
            if "subtitle_parent_id" in config and cached_asset is None:
                raise MediaError("The saved YouTube segment is missing. Generate the clip again.")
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
            if cached_asset is None:
                downloaded = Path(folder) / "segment.mp4"
                update_lease(engine, claim, stage="checking_source", progress_percent=5)
                facts = reuse_segment(engine, settings, video_id, start_ms, end_ms, downloaded, heartbeat)
                if facts is None:
                    update_lease(engine, claim, stage="downloading", progress_percent=10)
                    facts = download_segment(video_id, start_ms, end_ms, downloaded, heartbeat)
            else:
                downloaded = settings.media_path(cached_asset.kind, cached_asset.id)
                update_lease(engine, claim, stage="checking_source", progress_percent=15)
                if not downloaded.is_file() or file_hash(downloaded, heartbeat) != cached_asset.sha256:
                    raise MediaError("The saved YouTube segment is missing or has changed. Generate the clip again.")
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
            cues = []
            if caption_options:
                words = []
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
                if cached is not None:
                    words = timed_words(cached.cues, config["subtitle_edits"], actual_duration_ms, style.offset_ms)
                elif transcript_id:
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
                            asr_command(downloaded, target, actual_duration_ms, caption_options.get("language")),
                            heartbeat, max(min_timeout, min(21_600, actual_duration_ms // 1000 * 15)),
                        )
                        if json.loads(raw) != {"schema_version": 1, "segments": []}:
                            cues = caption_cues(parse_transcript(raw, "json", actual_duration_ms))
                    except (MediaError, ValueError) as exc:
                        raise MediaError("Local speech recognition failed or found no usable speech.") from exc
                    words = timed_words(cues, {}, actual_duration_ms, style.offset_ms)

                if words:
                    def track(directory, width, height):
                        painter = Painter(words, style, width, height, font_path)
                        return atlas(painter, actual_duration_ms, directory, heartbeat)

            crop_x_expr = None
            tracking_layout = config.get("layout")
            if cached is not None:
                crop_x_expr = cached.crop_x_expr
            elif tracking_layout in ("auto", "person"):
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
            segment_asset = None
            if cues:
                segment_asset = Asset(id=new_id(), kind="segments", bytes=downloaded.stat().st_size,
                                      sha256=file_hash(downloaded, heartbeat))

            with Session(engine) as db, db.begin():
                db.execute(text("BEGIN IMMEDIATE"))
                job = require_lease(db, claim)
                db.add(output_asset)
                if segment_asset is not None:
                    db.add(segment_asset)
                db.flush()
                item = db.scalars(select(Export).where(Export.job_id == job.id)).one()
                if segment_asset is not None:
                    path = settings.media_path(segment_asset.kind, segment_asset.id)
                    downloaded.rename(path)
                    saved_segment = path
                    db.add(YouTubeClipMedia(clip_id=item.clip_id, asset_id=segment_asset.id,
                                            duration_ms=actual_duration_ms, cues=cues, crop_x_expr=crop_x_expr))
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
        if saved_segment is not None and not committed:
            saved_segment.unlink(missing_ok=True)

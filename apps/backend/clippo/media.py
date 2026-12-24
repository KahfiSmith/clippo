"""Bounded FFmpeg operations for supported local media."""

import json
import math
import os
import signal
import subprocess
import time
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from .contracts import MediaFacts

MP4_INPUT = ("-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0")
MAX_DURATION_MS = 4 * 60 * 60 * 1000


class MediaError(Exception):
    pass


def run_media(args: list[str], heartbeat: Callable[[], None], timeout: int, *, interval: float = 4) -> bytes:
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=os.name == 'posix',
        )
    except FileNotFoundError as exc:
        raise MediaError("Install FFmpeg and FFprobe, then try again.") from exc
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MediaError("Media processing exceeded the time limit.")
            try:
                stdout, _ = process.communicate(timeout=min(interval, remaining))
                break
            except subprocess.TimeoutExpired:
                heartbeat()
        if process.returncode:
            raise MediaError("FFmpeg could not process this file. Check that it is a playable MP4.")
        return stdout
    finally:
        if process.poll() is None:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.wait()


def probe(path: Path, heartbeat: Callable[[], None]) -> MediaFacts:
    stdout = run_media([
        "ffprobe", "-v", "error", *MP4_INPUT,
        "-show_entries",
        "format=duration:stream=codec_type,width,height,avg_frame_rate,r_frame_rate:"
        "stream_disposition=attached_pic:stream_side_data=rotation",
        "-of", "json", str(path),
    ], heartbeat, 30)
    try:
        payload = json.loads(stdout)
        streams = payload["streams"]
        video = next(stream for stream in streams if stream["codec_type"] == "video"
                     and not stream.get("disposition", {}).get("attached_pic"))
        width, height = video["width"], video["height"]
        rotation = next((side["rotation"] for side in video.get("side_data_list", [])
                         if "rotation" in side), 0)
        if round(rotation) % 180 == 90:
            width, height = height, width
        duration_ms = int(float(payload["format"]["duration"]) * 1000)
        rate = video["avg_frame_rate"]
        if rate == "0/0":
            rate = video["r_frame_rate"]
        fps = float(Fraction(rate))
    except (KeyError, ValueError, TypeError, ArithmeticError, StopIteration) as exc:
        raise MediaError("This file does not have readable video timing or dimensions.") from exc
    if (not 0 < duration_ms <= MAX_DURATION_MS or not 2 <= width <= 4096
            or not 2 <= height <= 4096 or not math.isfinite(fps) or not 0 < fps <= 120):
        raise MediaError("Use a video up to four hours, 4096 pixels per side, and 120 fps.")
    return MediaFacts(duration_ms=duration_ms, width=width, height=height, fps=fps,
                      has_audio=any(stream["codec_type"] == "audio" for stream in streams))


def run_encoder(args, heartbeat, timeout, output, duration_ms, report=None):
    if report is None:
        run_media(args, heartbeat, timeout)
        return

    with TemporaryDirectory(prefix="progress-", dir=output.parent) as directory:
        progress = Path(directory) / "ffmpeg.log"
        offset = 0
        last = 0

        def poll():
            nonlocal offset, last
            percent = last
            if progress.is_file():
                with progress.open("rb") as stream:
                    stream.seek(offset)
                    for line in stream:
                        if not line.endswith(b"\n"):
                            break
                        offset += len(line)
                        key, _, value = line.strip().partition(b"=")
                        if key == b"out_time_us" and value.isdigit():
                            percent = max(percent, min(99, int(value) // (duration_ms * 10)))
            if percent > last:
                report(percent)
                last = percent
            else:
                heartbeat()

        run_media([args[0], "-progress", str(progress), "-stats_period", "0.5",
                   "-nostats", *args[1:]], poll, timeout, interval=1)
        poll()


def transcode(
    source: Path,
    output: Path,
    heartbeat: Callable[[], None],
    duration_ms: int,
    *,
    start_ms: int = 0,
    proxy: bool = False,
    report: Callable[[int], None] | None = None,
) -> None:
    width, height = (854, 480) if proxy else (1920, 1920)
    bound = (
        f"scale=w='min(iw,{width})':h='min(ih,{height})':"
        "force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1"
    )
    seek = [] if proxy else ["-ss", f"{start_ms / 1000:.3f}"]
    cut = [] if proxy else ["-t", f"{duration_ms / 1000:.3f}"]
    run_encoder([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
        "-filter_threads", "2", *seek, *MP4_INPUT, "-threads", "2", "-i", str(source),
        *cut, "-map", "0:V:0", "-map", "0:a:0?", "-map_metadata", "-1",
        "-map_chapters", "-1", "-vf", bound, "-fps_mode", "vfr",
        "-c:v", "libx264", "-threads:v", "2", "-preset", "veryfast",
        "-crf", "25" if proxy else "20", "-maxrate", "2M" if proxy else "16M",
        "-bufsize", "4M" if proxy else "32M", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(output),
    ], heartbeat, max(120, min(7200, duration_ms // 1000 * 8)), output, duration_ms, report)


def validate_output(
    path: Path, heartbeat: Callable[[], None], source: MediaFacts, duration_ms: int,
) -> None:
    media = probe(path, heartbeat)
    tolerance_ms = max(100, math.ceil(2000 / source.fps))
    if abs(media.duration_ms - duration_ms) > tolerance_ms or media.has_audio != source.has_audio:
        raise MediaError("The output did not preserve the expected duration or audio stream.")
    run_media([
        "ffmpeg", "-v", "error", "-xerror", "-nostdin", *MP4_INPUT, "-i", str(path),
        "-map", "0:V:0", "-frames:v", "1", "-f", "null", "-",
    ], heartbeat, 30)

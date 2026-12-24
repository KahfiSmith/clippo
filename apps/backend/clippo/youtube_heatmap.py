"""Read public YouTube watch-page timing metadata without requesting media."""

import json
import re
from http.client import HTTPException
from typing import Literal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import BaseModel

from .media import MAX_DURATION_MS

MAX_PAGE_BYTES = 4 * 1024 * 1024
MARKER_ARRAY = re.compile(r'"(?:markers|heatMarkers)"\s*:\s*(?=\[)')

PLAYER_DETAILS = re.compile(r"\bytInitialPlayerResponse\s*=\s*(?=\{)")


class VideoMetadata(BaseModel):
    title: str
    channel: str | None = None
    duration_ms: int | None = None


def video_metadata(page: str, video_id: str) -> VideoMetadata | None:
    match = PLAYER_DETAILS.search(page)
    if not match:
        return None
    try:
        player, _ = json.JSONDecoder().raw_decode(page, match.end())
    except (ValueError, RecursionError):
        return None
    details = player.get("videoDetails")
    if not isinstance(details, dict) or details.get("videoId") != video_id:
        return None
    title, channel = details.get("title"), details.get("author")
    if not isinstance(title, str) or not title.strip():
        return None
    try:
        seconds = int(details.get("lengthSeconds", 0))
    except (TypeError, ValueError, OverflowError):
        seconds = 0
    return VideoMetadata(
        title=title.strip()[:250],
        channel=(channel.strip()[:120] or None) if isinstance(channel, str) else None,
        duration_ms=seconds * 1000 if 0 < seconds <= MAX_DURATION_MS // 1000 else None,
    )


class Moment(BaseModel):
    start_ms: int
    end_ms: int
    score: float


class HeatmapView(BaseModel):
    status: Literal["available", "no_markers", "unavailable"]
    moments: list[Moment]
    video: VideoMetadata | None = None


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def public_page(video_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Invalid video ID")
    query = urlencode({"v": video_id})
    request = Request(f"https://www.youtube.com/watch?{query}", headers={
        "Accept": "text/html", "User-Agent": "Mozilla/5.0",
    })
    with build_opener(NoRedirects()).open(request, timeout=6) as response:
        if response.headers.get_content_type() != "text/html":
            raise ValueError("Unexpected watch-page response")
        return response.read(MAX_PAGE_BYTES).decode("utf-8", errors="replace")


def heatmap_moments(page: str, duration_ms: int, *, padding_ms: int = 0, limit: int = 10) -> list[Moment]:
    markers = {}
    decoder = json.JSONDecoder()
    for match in MARKER_ARRAY.finditer(page):
        try:
            rows, _ = decoder.raw_decode(page, match.end())
        except (ValueError, RecursionError):
            continue
        for row in rows[:10_000]:
            if not isinstance(row, dict):
                continue
            marker = row.get("heatMarkerRenderer", row)
            if not isinstance(marker, dict):
                continue
            try:
                start = int(marker["startMillis"])
                length = int(marker["durationMillis"])
                score = float(marker["intensityScoreNormalized"])
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if 0 <= start < MAX_DURATION_MS and 0 < length <= MAX_DURATION_MS - start and 0 <= score <= 1:
                markers[(start, length)] = max(score, markers.get((start, length), 0))

    if not markers:
        return []
    timeline_end = max(start + length for start, length in markers)
    # Sparse markers can end before the video. Avoid extrapolating beyond reported timing.
    span = min(duration_ms, timeline_end)
    result = []
    for (start, length), score in sorted(markers.items(), key=lambda item: (-item[1], item[0])):
        if score < .4:
            break
        first = max(0, min(start + length // 2 - span // 2, timeline_end - span))
        last = min(timeline_end, first + span + padding_ms)
        first = max(0, first - padding_ms)
        if any(min(last, item.end_ms) - max(first, item.start_ms) > min(
            last - first, item.end_ms - item.start_ms,
        ) // 2 for item in result):
            continue
        result.append(Moment(start_ms=first, end_ms=last, score=score))
        if len(result) == limit:
            break
    return result


def find_moments(video_id: str, duration_ms: int, *, padding_ms: int = 0, limit: int = 10) -> HeatmapView:
    try:
        page = public_page(video_id)
    except (URLError, HTTPException, OSError, ValueError):
        return HeatmapView(status="unavailable", moments=[])
    moments = heatmap_moments(page, duration_ms, padding_ms=padding_ms, limit=limit)
    return HeatmapView(
        status="available" if moments else "no_markers", moments=moments,
        video=video_metadata(page, video_id),
    )

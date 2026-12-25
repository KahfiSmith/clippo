"""Build horizontal crop paths from face tracking and optional speech cues."""

from __future__ import annotations

import os
import time
import wave
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

import numpy as np

from .media import MP4_INPUT, MediaError, run_media

YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"
YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    f"face_detection_yunet/{YUNET_FILENAME}"
)
YUNET_MIN_BYTES = 100_000
SAMPLE_FPS = 8.0
MAX_PROCESS_WIDTH = 768
MIN_HOLD_MS = 450
FACE_LOSS_MS = 450
EVIDENCE_MS = 120
SWITCH_RATIO = 1.25
SCENE_CUT_DIFF = 28.0
MERGE_DELTA_X = 0.025
PAN_MAX_DELTA_X = 0.16
PAN_MS = 220
MAX_SEGMENTS = 60
MAX_PERSON_SEGMENTS = 450
PERSON_PAN_RATE = .42


@dataclass(frozen=True)
class CropSegment:
    start_ms: int
    end_ms: int
    center_x: float
    pan_ms: int = 0
    end_center_x: float | None = None


@dataclass
class _Track:
    track_id: int
    center_x: float
    center_y: float
    last_ms: int
    mouth_patch: np.ndarray | None
    head_patch: np.ndarray | None
    score: float = 0.0


@dataclass
class _SpeakerChoice:
    active_id: int | None = None
    last_seen_ms: int = 0
    last_switch_ms: int = 0
    challenger_id: int | None = None
    challenger_since_ms: int = 0

    def select(self, visible: list[_Track], now_ms: int, speech_present: bool) -> _Track | None:
        current = next((track for track in visible if track.track_id == self.active_id), None)
        if current is not None:
            self.last_seen_ms = now_ms
        elif self.active_id is not None and now_ms - self.last_seen_ms < FACE_LOSS_MS:
            self.challenger_id = None
            return None

        if len(visible) == 1:
            leader = visible[0]
        elif speech_present and visible and (current is None or now_ms - self.last_switch_ms >= MIN_HOLD_MS):
            leader, runner_up, *_ = sorted(visible, key=lambda track: track.score, reverse=True)
            if leader.score <= max(1.2, runner_up.score * SWITCH_RATIO):
                leader = current
            elif leader is not current:
                if self.challenger_id != leader.track_id:
                    self.challenger_id = leader.track_id
                    self.challenger_since_ms = now_ms
                if now_ms - self.challenger_since_ms < EVIDENCE_MS:
                    return current
        else:
            leader = current

        self.challenger_id = None
        if leader is not None and leader is not current:
            self.active_id = leader.track_id
            self.last_switch_ms = self.last_seen_ms = now_ms
        return leader


def resolve_yunet_model(storage_root: Path) -> Path | None:
    """Return the path to the YuNet ONNX model, downloading once into storage/models if needed."""
    override = os.environ.get("CLIPPO_YUNET_MODEL", "").strip()
    if override:
        candidate = Path(override).resolve()
        return candidate if candidate.is_file() else None

    target = storage_root / "models" / YUNET_FILENAME
    if target.is_file() and target.stat().st_size >= YUNET_MIN_BYTES:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".onnx.part")
    try:
        with urlopen(YUNET_URL, timeout=20) as response:
            data = response.read(2 * 1024 * 1024)
        if len(data) < YUNET_MIN_BYTES:
            return None
        part.write_bytes(data)
        part.replace(target)
        return target
    except (OSError, URLError):
        part.unlink(missing_ok=True)
        return None


def _audio_rms_series(path: Path, start_ms: int, duration_ms: int, bin_ms: int, heartbeat) -> np.ndarray | None:
    if duration_ms <= 0 or bin_ms <= 0:
        return None
    with TemporaryDirectory(prefix="clippo-rms-") as folder:
        wav_path = Path(folder) / "audio.wav"
        try:
            run_media([
                "ffmpeg", "-v", "error", "-nostdin", "-y",
                "-ss", f"{start_ms / 1000:.3f}",
                *MP4_INPUT, "-i", str(path),
                "-t", f"{duration_ms / 1000:.3f}",
                "-map", "0:a:0", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                str(wav_path),
            ], heartbeat, 120)
            with wave.open(str(wav_path), "rb") as audio:
                raw = audio.readframes(audio.getnframes())
        except (MediaError, OSError, wave.Error):
            return None
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if samples.size == 0:
        return None
    step = max(1, int(16000 * bin_ms / 1000))
    count = max(1, int(np.ceil(duration_ms / bin_ms)))
    rms = np.zeros(count, dtype=np.float32)
    for i in range(count):
        chunk = samples[i * step:(i + 1) * step]
        if chunk.size:
            rms[i] = float(np.sqrt(np.mean(chunk * chunk)))
    peak = float(np.percentile(rms, 95)) if rms.size else 0.0
    return np.clip(rms / max(peak, 0.002), 0.0, 1.5)


def _crop_patch(gray: np.ndarray, x1: float, y1: float, x2: float, y2: float) -> np.ndarray | None:
    import cv2

    h, w = gray.shape[:2]
    left = max(0, min(w - 2, int(round(x1))))
    top = max(0, min(h - 2, int(round(y1))))
    right = max(left + 2, min(w, int(round(x2))))
    bottom = max(top + 2, min(h, int(round(y2))))
    patch = gray[top:bottom, left:right]
    if patch.size == 0:
        return None
    return cv2.resize(patch, (24, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


def _face_patches(gray: np.ndarray, face: np.ndarray) -> tuple[np.ndarray | None, np.ndarray | None]:
    fx, fy, fw, fh = (float(v) for v in face[:4])
    # YuNet landmarks: (re_x, re_y, le_x, le_y, nose_x, nose_y, rm_x, rm_y, lm_x, lm_y)
    rm_x, rm_y, lm_x, lm_y = (float(v) for v in face[10:14])
    mouth_cx = (rm_x + lm_x) / 2.0
    mouth_cy = (rm_y + lm_y) / 2.0
    mouth_w = max(fw * 0.42, abs(lm_x - rm_x) * 1.45, 10.0)
    mouth_h = max(fh * 0.24, 8.0)
    mouth = _crop_patch(
        gray,
        mouth_cx - mouth_w / 2.0,
        mouth_cy - mouth_h * 0.45,
        mouth_cx + mouth_w / 2.0,
        mouth_cy + mouth_h * 0.65,
    )
    head = _crop_patch(gray, fx + fw * 0.15, fy + fh * 0.05, fx + fw * 0.85, fy + fh * 0.42)
    return mouth, head


def choose_speaker_segments(
    samples: list[tuple[int, float, bool]],
    duration_ms: int,
    *,
    min_hold_ms: int = MIN_HOLD_MS,
    fallback_x: float = .5,
) -> list[CropSegment]:
    """Convert raw (time_ms, center_x, scene_cut) focus decisions into compact merged segments."""
    if duration_ms <= 0:
        return [CropSegment(0, 0, fallback_x)]
    if not samples:
        return [CropSegment(0, duration_ms, fallback_x)]

    segments: list[CropSegment] = []
    cur_start = 0
    cur_x = float(np.clip(samples[0][1], 0.0, 1.0))
    pan_ms = 0

    for time_ms, target_x, scene_cut in samples[1:]:
        clamped_x = float(np.clip(target_x, 0.0, 1.0))
        delta = abs(clamped_x - cur_x)
        if time_ms >= duration_ms or delta < MERGE_DELTA_X:
            continue
        if not scene_cut and time_ms - cur_start < min_hold_ms:
            continue
        segments.append(CropSegment(cur_start, time_ms, round(cur_x, 4), pan_ms))
        pan_ms = PAN_MS if not scene_cut and delta <= PAN_MAX_DELTA_X else 0
        cur_start = time_ms
        cur_x = clamped_x

    segments.append(CropSegment(cur_start, duration_ms, round(cur_x, 4), pan_ms))
    if len(segments) <= MAX_SEGMENTS:
        return segments

    # Bound FFmpeg expression depth by merging shortest adjacent segments when very long.
    while len(segments) > MAX_SEGMENTS:
        idx = min(range(len(segments)), key=lambda i: segments[i].end_ms - segments[i].start_ms)
        if idx == 0:
            nxt = segments[1]
            segments[0:2] = [CropSegment(segments[0].start_ms, nxt.end_ms, nxt.center_x)]
        else:
            prev = segments[idx - 1]
            segments[idx - 1:idx + 1] = [CropSegment(prev.start_ms, segments[idx].end_ms, prev.center_x, prev.pan_ms)]
    return segments


def choose_person_segments(samples, duration_ms, fallback_x=.5):
    if not samples:
        return [CropSegment(0, duration_ms, fallback_x)]

    first = samples[0][1]
    points = [(0, first, False)]
    previous_ms, center = samples[0][0], first
    for at, target, scene_cut in samples[1:]:
        if at >= duration_ms:
            break
        step = (at - previous_ms) / 1000 * PERSON_PAN_RATE
        center = target if scene_cut else center + max(-step, min(step, (target - center) * .55))
        points.append((at, center, scene_cut))
        previous_ms = at

    if len(points) > MAX_PERSON_SEGMENTS:
        cuts = [index for index, point in enumerate(points[1:-1], 1) if point[2]]
        if len(cuts) >= MAX_PERSON_SEGMENTS - 2:
            keep = cuts[::ceil(len(cuts) / (MAX_PERSON_SEGMENTS - 2))]
        else:
            stride = ceil((len(points) - 2) / (MAX_PERSON_SEGMENTS - 2 - len(cuts)))
            keep = sorted(set(cuts).union(range(1, len(points) - 1, stride)))
        points = [points[0], *(points[index] for index in keep), points[-1]]

    segments = [
        CropSegment(start, stop, x, end_center_x=None if cut else next_x)
        for (start, x, _), (stop, next_x, cut) in zip(points, points[1:])
    ]
    at, x, _ = points[-1]
    return [*segments, CropSegment(at, duration_ms, x)]


def track_reframe(
    path: Path,
    start_ms: int,
    duration_ms: int,
    storage_root: Path,
    heartbeat=None,
    *,
    fallback_x: float = .5,
    visual_only: bool = False,
) -> list[CropSegment]:
    """Analyze [start_ms, start_ms + duration_ms] and return horizontal crop focus segments."""
    if duration_ms <= 0:
        return [CropSegment(0, 0, fallback_x)]
    model_path = resolve_yunet_model(storage_root)
    if model_path is None:
        return [CropSegment(0, duration_ms, fallback_x)]

    import cv2
    from .person_track import PersonTrack

    step_ms = round(1000 / (12 if visual_only else SAMPLE_FPS))
    audio_rms = None if visual_only else _audio_rms_series(
        path, start_ms, duration_ms, step_ms, heartbeat or (lambda: None),
    )

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        cap.release()
        return [CropSegment(0, duration_ms, fallback_x)]

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        raw_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        raw_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if raw_w <= 0 or raw_h <= 0:
            return [CropSegment(0, duration_ms, fallback_x)]
        scale = min(1.0, MAX_PROCESS_WIDTH / raw_w)
        proc_w = max(64, int(round(raw_w * scale)))
        proc_h = max(64, int(round(raw_h * scale)))

        try:
            detector = cv2.FaceDetectorYN.create(
                str(model_path), "", (proc_w, proc_h),
                score_threshold=0.72, nms_threshold=0.3, top_k=64,
            )
        except cv2.error:
            return [CropSegment(0, duration_ms, fallback_x)]

        if start_ms > 0:
            cap.set(cv2.CAP_PROP_POS_MSEC, float(start_ms))

        tracks: list[_Track] = []
        next_track_id = 1
        choice = _SpeakerChoice()
        person = PersonTrack() if visual_only else None
        last_center_x = fallback_x
        prev_gray: np.ndarray | None = None
        decisions: list[tuple[int, float, bool]] = []
        frame_idx = 0
        next_sample_ms = 0
        last_beat = time.monotonic()

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            pts = cap.get(cv2.CAP_PROP_POS_MSEC)
            rel_ms = round(pts - start_ms) if pts > 0 and np.isfinite(pts) else round(frame_idx * 1000.0 / fps)
            frame_idx += 1
            if rel_ms >= duration_ms:
                break
            if heartbeat and time.monotonic() - last_beat >= 3:
                heartbeat()
                last_beat = time.monotonic()
            if rel_ms < next_sample_ms:
                continue
            next_sample_ms = (rel_ms // step_ms + 1) * step_ms

            if scale < 1.0:
                small = cv2.resize(frame, (proc_w, proc_h), interpolation=cv2.INTER_AREA)
            else:
                small = frame
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

            scene_cut = False
            if prev_gray is not None:
                diff = float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32))))
                if diff >= SCENE_CUT_DIFF:
                    scene_cut = True
                    tracks.clear()
                    choice = _SpeakerChoice()
                    last_center_x = fallback_x
                    if person is not None:
                        person = PersonTrack()
            previous_gray = None if scene_cut else prev_gray
            prev_gray = gray

            _, faces = detector.detect(small)
            faces = [
                face for face in faces if face[2] >= max(16, proc_w * .025) and face[3] >= max(16, proc_h * .04)
            ] if faces is not None else []
            if person is not None:
                center = person.observe(gray, previous_gray, faces, rel_ms)
                if center is not None:
                    last_center_x = center
                decisions.append((rel_ms, last_center_x, scene_cut))
                continue
            bin_idx = min(len(audio_rms) - 1, max(0, rel_ms // step_ms)) if audio_rms is not None else 0
            speech_present = audio_rms is not None and float(audio_rms[bin_idx]) >= .16

            tracks = [track for track in tracks if rel_ms - track.last_ms <= FACE_LOSS_MS]
            matched_ids: set[int] = set()
            visible: list[_Track] = []
            for face in faces:
                fx, fy, fw, fh = (float(v) for v in face[:4])
                cx = (fx + fw / 2.0) / proc_w
                cy = (fy + fh / 2.0) / proc_h
                mouth, head = _face_patches(gray, face)

                best_track = None
                best_dist = 0.14
                for track in tracks:
                    if track.track_id in matched_ids:
                        continue
                    dist = abs(track.center_x - cx) + abs(track.center_y - cy) * 0.7
                    if dist < best_dist:
                        best_dist = dist
                        best_track = track

                if best_track is None:
                    best_track = _Track(next_track_id, cx, cy, rel_ms, mouth, head)
                    next_track_id += 1
                    tracks.append(best_track)
                else:
                    mouth_motion = 0.0
                    if (rel_ms - best_track.last_ms <= 2 * step_ms
                            and best_track.mouth_patch is not None and mouth is not None):
                        mouth_delta = float(np.mean(np.abs(mouth - best_track.mouth_patch)))
                        head_delta = (
                            float(np.mean(np.abs(head - best_track.head_patch)))
                            if best_track.head_patch is not None and head is not None
                            else 0.0
                        )
                        mouth_motion = max(0.0, mouth_delta - .9 * head_delta)
                    best_track.score = best_track.score * .6 + (mouth_motion * .4 if speech_present else 0)
                    best_track.center_x = best_track.center_x * 0.35 + cx * 0.65
                    best_track.center_y = best_track.center_y * 0.35 + cy * 0.65
                    best_track.last_ms = rel_ms
                    best_track.mouth_patch = mouth
                    best_track.head_patch = head

                matched_ids.add(best_track.track_id)
                visible.append(best_track)

            chosen = choice.select(visible, rel_ms, speech_present)
            if chosen is not None:
                last_center_x = chosen.center_x
            decisions.append((rel_ms, last_center_x, scene_cut))
    finally:
        cap.release()

    if visual_only:
        return choose_person_segments(decisions, duration_ms, fallback_x)
    return choose_speaker_segments(decisions, duration_ms, fallback_x=fallback_x)


def crop_x_expression(segments: list[CropSegment]) -> str:
    """Build a resolution-independent FFmpeg crop x expression for face center_x segments."""
    if not segments:
        return "(iw-ow)/2"

    def clamped(center_x: float) -> float:
        return round(max(0.0, min(1.0, center_x)), 4)

    if len(segments) == 1:
        return f"clip(iw*{clamped(segments[0].center_x)}-ow/2,0,iw-ow)"

    def focus(index: int) -> str:
        segment = segments[index]
        target = clamped(segment.center_x)
        if segment.end_center_x is not None:
            end = clamped(segment.end_center_x)
            if target == end:
                return str(target)
            duration = (segment.end_ms - segment.start_ms) / 1000
            return f"{target}+({end}-{target})*clip((t-{segment.start_ms / 1000:.3f})/{duration:.3f},0,1)"
        if index == 0 or segment.pan_ms <= 0:
            return str(target)
        previous = clamped(segments[index - 1].center_x)
        duration = min(segment.pan_ms, segment.end_ms - segment.start_ms) / 1000
        return f"{previous}+({target}-{previous})*clip((t-{segment.start_ms / 1000:.3f})/{duration:.3f},0,1)"

    if len(segments) > MAX_SEGMENTS:
        def tree(start, stop):
            if stop - start == 1:
                return focus(start)
            middle = (start + stop) // 2
            return f"if(lt(t,{segments[middle - 1].end_ms / 1000:.3f}),{tree(start, middle)},{tree(middle, stop)})"

        expr = tree(0, len(segments))
    else:
        expr = focus(len(segments) - 1)
        for index in range(len(segments) - 2, -1, -1):
            expr = f"if(lt(t,{segments[index].end_ms / 1000:.3f}),{focus(index)},{expr})"
    return f"clip(iw*({expr})-ow/2,0,iw-ow)"

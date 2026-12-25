"""Automatic active-speaker tracking using OpenCV YuNet ONNX and audio-weighted mouth motion."""

from __future__ import annotations

import os
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

import numpy as np

from .media import MP4_INPUT

YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"
YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    f"face_detection_yunet/{YUNET_FILENAME}"
)
YUNET_MIN_BYTES = 100_000
SAMPLE_FPS = 5.0
MAX_PROCESS_WIDTH = 640
MIN_HOLD_MS = 1200
SWITCH_RATIO = 1.25
SCENE_CUT_DIFF = 28.0
MERGE_DELTA_X = 0.08
MAX_SEGMENTS = 60


@dataclass(frozen=True)
class CropSegment:
    start_ms: int
    end_ms: int
    center_x: float


@dataclass
class _Track:
    track_id: int
    center_x: float
    center_y: float
    area: float
    last_ms: int
    mouth_patch: np.ndarray | None
    head_patch: np.ndarray | None
    score: float = 0.0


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


def _audio_rms_series(path: Path, start_ms: int, duration_ms: int, bin_ms: int) -> np.ndarray | None:
    if duration_ms <= 0 or bin_ms <= 0:
        return None
    with TemporaryDirectory(prefix="clippo-rms-") as folder:
        wav_path = Path(folder) / "audio.wav"
        result = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-y",
                "-ss", f"{start_ms / 1000:.3f}",
                *MP4_INPUT, "-i", str(path),
                "-t", f"{duration_ms / 1000:.3f}",
                "-map", "0:a:0", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                str(wav_path),
            ],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120,
        )
        if result.returncode != 0 or not wav_path.is_file():
            return None
        try:
            with wave.open(str(wav_path), "rb") as audio:
                raw = audio.readframes(audio.getnframes())
        except (OSError, wave.Error):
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
    if peak <= 1e-4:
        return None
    return np.clip(rms / peak, 0.0, 1.5)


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
) -> list[CropSegment]:
    """Convert raw (time_ms, center_x, scene_cut) focus decisions into compact merged segments."""
    if duration_ms <= 0:
        return [CropSegment(0, 0, 0.5)]
    if not samples:
        return [CropSegment(0, duration_ms, 0.5)]

    segments: list[CropSegment] = []
    cur_start = 0
    cur_x = float(np.clip(samples[0][1], 0.0, 1.0))

    for time_ms, target_x, scene_cut in samples[1:]:
        clamped_x = float(np.clip(target_x, 0.0, 1.0))
        if abs(clamped_x - cur_x) < MERGE_DELTA_X:
            continue
        if not scene_cut and time_ms - cur_start < min_hold_ms:
            continue
        segments.append(CropSegment(cur_start, time_ms, round(cur_x, 4)))
        cur_start = time_ms
        cur_x = clamped_x

    segments.append(CropSegment(cur_start, duration_ms, round(cur_x, 4)))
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
            segments[idx - 1:idx + 1] = [CropSegment(prev.start_ms, segments[idx].end_ms, prev.center_x)]
    return segments


def track_active_speaker(
    path: Path,
    start_ms: int,
    duration_ms: int,
    storage_root: Path,
    heartbeat=None,
) -> list[CropSegment]:
    """Analyze [start_ms, start_ms + duration_ms] and return horizontal crop focus segments."""
    if duration_ms <= 0:
        return [CropSegment(0, 0, 0.5)]
    model_path = resolve_yunet_model(storage_root)
    if model_path is None:
        return [CropSegment(0, duration_ms, 0.5)]

    import cv2

    step_ms = round(1000.0 / SAMPLE_FPS)
    audio_rms = _audio_rms_series(path, start_ms, duration_ms, step_ms)

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return [CropSegment(0, duration_ms, 0.5)]

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        raw_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        raw_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if raw_w <= 0 or raw_h <= 0:
            return [CropSegment(0, duration_ms, 0.5)]
        scale = min(1.0, MAX_PROCESS_WIDTH / raw_w)
        proc_w = max(64, int(round(raw_w * scale)))
        proc_h = max(64, int(round(raw_h * scale)))

        detector = cv2.FaceDetectorYN.create(
            str(model_path), "", (proc_w, proc_h),
            score_threshold=0.72, nms_threshold=0.3, top_k=12,
        )

        if start_ms > 0:
            cap.set(cv2.CAP_PROP_POS_MSEC, float(start_ms))

        stride = max(1, int(round(fps / SAMPLE_FPS)))
        tracks: list[_Track] = []
        next_track_id = 1
        active_id: int | None = None
        last_switch_ms = -MIN_HOLD_MS
        last_center_x = 0.5
        prev_gray: np.ndarray | None = None
        decisions: list[tuple[int, float, bool]] = []
        frame_idx = 0
        last_beat = 0

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            rel_ms = int(round(frame_idx * 1000.0 / fps))
            if rel_ms > duration_ms:
                break
            if frame_idx % stride != 0:
                frame_idx += 1
                continue
            frame_idx += 1

            if heartbeat and rel_ms - last_beat >= 3000:
                heartbeat()
                last_beat = rel_ms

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
                    active_id = None
            prev_gray = gray

            _, faces = detector.detect(small)
            if faces is None or len(faces) == 0:
                tracks = [t for t in tracks if rel_ms - t.last_ms <= 600]
                decisions.append((rel_ms, last_center_x, scene_cut))
                continue

            bin_idx = min(len(audio_rms) - 1, max(0, rel_ms // step_ms)) if audio_rms is not None else 0
            audio_weight = 1.0 if audio_rms is None else float(audio_rms[bin_idx])
            speech_present = audio_rms is None or audio_weight >= 0.16

            matched_ids: set[int] = set()
            for face in faces:
                fx, fy, fw, fh = (float(v) for v in face[:4])
                if fw < proc_w * 0.04 or fh < proc_h * 0.05:
                    continue
                cx = (fx + fw / 2.0) / proc_w
                cy = (fy + fh / 2.0) / proc_h
                area = (fw * fh) / (proc_w * proc_h)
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
                    best_track = _Track(next_track_id, cx, cy, area, rel_ms, mouth, head, score=0.0)
                    next_track_id += 1
                    tracks.append(best_track)
                else:
                    mouth_motion = 0.0
                    if best_track.mouth_patch is not None and mouth is not None:
                        mouth_delta = float(np.mean(np.abs(mouth - best_track.mouth_patch)))
                        head_delta = (
                            float(np.mean(np.abs(head - best_track.head_patch)))
                            if best_track.head_patch is not None and head is not None
                            else 0.0
                        )
                        mouth_motion = max(0.0, mouth_delta - 0.65 * head_delta)
                    instant = mouth_motion * (0.25 + audio_weight) * (0.8 + min(area * 8.0, 0.8))
                    if speech_present:
                        best_track.score = best_track.score * 0.6 + instant * 0.4
                    else:
                        best_track.score *= 0.82
                    best_track.center_x = best_track.center_x * 0.35 + cx * 0.65
                    best_track.center_y = best_track.center_y * 0.35 + cy * 0.65
                    best_track.area = area
                    best_track.last_ms = rel_ms
                    best_track.mouth_patch = mouth
                    best_track.head_patch = head

                matched_ids.add(best_track.track_id)

            tracks = [t for t in tracks if rel_ms - t.last_ms <= 600]
            if not tracks:
                decisions.append((rel_ms, last_center_x, scene_cut))
                continue

            if len(tracks) == 1:
                chosen = tracks[0]
            else:
                ranked = sorted(tracks, key=lambda t: (t.score, t.area), reverse=True)
                leader = ranked[0]
                current = next((t for t in tracks if t.track_id == active_id), None)
                if current is None:
                    chosen = leader
                elif scene_cut or (
                    rel_ms - last_switch_ms >= MIN_HOLD_MS
                    and leader.track_id != current.track_id
                    and speech_present
                    and leader.score > max(1.2, current.score * SWITCH_RATIO)
                ):
                    chosen = leader
                else:
                    chosen = current

            if chosen.track_id != active_id:
                active_id = chosen.track_id
                last_switch_ms = rel_ms
            last_center_x = chosen.center_x
            decisions.append((rel_ms, last_center_x, scene_cut))
    finally:
        cap.release()

    return choose_speaker_segments(decisions, duration_ms)


def crop_x_expression(segments: list[CropSegment]) -> str:
    """Build a resolution-independent FFmpeg crop x expression for face center_x segments."""
    if not segments:
        return "(iw-ow)/2"

    def clamped(center_x: float) -> float:
        return round(max(0.0, min(1.0, center_x)), 4)

    if len(segments) == 1:
        return f"clip(iw*{clamped(segments[0].center_x)}-ow/2,0,iw-ow)"

    expr = f"{clamped(segments[-1].center_x)}"
    for segment in reversed(segments[:-1]):
        expr = f"if(lt(t,{segment.end_ms / 1000:.3f}),{clamped(segment.center_x)},{expr})"
    return f"clip(iw*({expr})-ow/2,0,iw-ow)"

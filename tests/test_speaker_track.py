"""Tests for automatic active-speaker tracking and dynamic FFmpeg crop expressions."""

from types import SimpleNamespace

import cv2
import numpy as np

from clippo import speaker_track
from clippo.editor import Document, Layer
from clippo.editor_render import render
from clippo.media import probe
from clippo.person_track import PersonTrack
from clippo.speaker_track import (
    CropSegment,
    _SpeakerChoice,
    _Track,
    choose_person_segments,
    choose_speaker_segments,
    crop_x_expression,
    track_reframe,
)

from test_m1 import ffmpeg, fixture_video


def test_choose_speaker_segments_merges_jitter_and_honors_hold_and_scene_cut():
    samples = [
        (0, 0.22, False),
        (200, 0.24, False),      # jitter < MERGE_DELTA_X -> merged
        (600, 0.80, False),      # before min_hold_ms -> ignored
        (1400, 0.80, False),     # after min_hold_ms -> switch
        (1800, 0.30, True),      # scene cut -> snap immediately despite hold
        (2400, 0.31, False),     # jitter -> merged
    ]
    segments = choose_speaker_segments(samples, 3000, min_hold_ms=1200)
    assert segments == [
        CropSegment(0, 1400, 0.22),
        CropSegment(1400, 1800, 0.8),
        CropSegment(1800, 3000, 0.3),
    ]


def test_crop_x_expression_single_and_multiple_segments():
    assert crop_x_expression([]) == "(iw-ow)/2"
    assert crop_x_expression([CropSegment(0, 2000, 0.25)]) == "clip(iw*0.25-ow/2,0,iw-ow)"
    multi = crop_x_expression([
        CropSegment(0, 1500, 0.2),
        CropSegment(1500, 3000, 0.8),
    ])
    assert multi == "clip(iw*(if(lt(t,1.500),0.2,0.8))-ow/2,0,iw-ow)"


def test_speaker_change_requires_sustained_motion_and_holds_through_dropout():
    left = _Track(1, .2, .5, 0, None, None, score=4)
    right = _Track(2, .8, .5, 0, None, None, score=0)
    choice = _SpeakerChoice()

    assert choice.select([left, right], 0, True) is None
    assert choice.select([left, right], 125, True) is left
    right.score = 6
    assert choice.select([left, right], 625, False) is left
    assert choice.select([left, right], 750, True) is left
    assert choice.select([left, right], 875, True) is right
    assert choice.select([left], 1000, True) is None
    assert choice.select([left, right], 1125, True) is right


def test_small_reframing_pans_and_scene_cut_snaps():
    segments = choose_speaker_segments([(0, .25, False), (500, .31, False), (650, .73, True)], 2000)
    assert segments[0] == CropSegment(0, 500, .25)
    assert 0 < segments[1].pan_ms
    assert segments[2] == CropSegment(650, 2000, .73)
    assert "clip((t-0.500)/0.150,0,1)" in crop_x_expression(segments)


def test_person_lock_uses_torso_motion_without_switching_to_other_face():
    initial = np.zeros((180, 320), dtype=np.uint8)
    # The texture belongs to the subject's shirt below the face box.
    initial[64:108, 48:82] = np.random.default_rng(7).integers(0, 256, (44, 34), dtype=np.uint8)
    shifted = np.roll(initial, 12, axis=1)
    face = (44, 28, 44, 48)
    other = (220, 26, 56, 53)
    tracker = PersonTrack()
    assert tracker.observe(initial, None, [face], 0) == 66 / 320
    assert abs(tracker.observe(shifted, initial, [other], 125) - 78 / 320) < .005
    assert tracker.observe(shifted, shifted, [other], 1000) == 248 / 320


def test_person_crop_is_rate_limited_interpolated_and_resets_at_scene_cut():
    segments = choose_person_segments(
        [(0, .25, False), (100, .8, False), (200, .8, False), (300, .65, True)], 500,
    )
    assert np.isclose(segments[0].end_center_x, .292)
    assert segments[1].end_center_x > segments[0].end_center_x
    assert segments[2].end_center_x is None
    assert segments[3].center_x == .65
    assert "clip((t-0.000)/0.100,0,1)" in crop_x_expression(segments)


def test_person_crop_long_path_stays_bounded_and_ffmpeg_accepts_it():
    samples = [(time_ms, .25 if time_ms < 1500 else .75, False) for time_ms in range(0, 3000, 4)]
    segments = choose_person_segments(samples, 3000)
    assert len(segments) <= speaker_track.MAX_PERSON_SEGMENTS
    expression = crop_x_expression(segments)
    ffmpeg("-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=3",
           "-vf", f"crop=w=100:h=180:x='{expression}'", "-f", "null", "-")


def test_person_tracking_does_not_need_audio(fixture_video, tmp_path, monkeypatch):
    sample = 0

    def detect(_frame):
        nonlocal sample
        sample += 1
        return None, np.array([[106 + sample * 4, 75, 44, 50]], dtype=np.float32)

    def unexpected_audio(*_):
        raise AssertionError("Visual tracking should not read audio")

    monkeypatch.setattr(speaker_track, "resolve_yunet_model", lambda _root: tmp_path / "mock.onnx")
    monkeypatch.setattr(speaker_track, "_audio_rms_series", unexpected_audio)
    monkeypatch.setattr(cv2, "FaceDetectorYN", SimpleNamespace(create=lambda *a, **kw: SimpleNamespace(detect=detect)))
    segments = track_reframe(fixture_video[0], 0, 2000, tmp_path, visual_only=True)
    assert segments[-1].center_x > segments[0].center_x + .08


def test_tracking_switches_between_two_visible_speakers_after_a_seek(fixture_video, tmp_path, monkeypatch):
    faces = np.array([[106, 75, 44, 50], [468, 60, 88, 100]], dtype=np.float32)
    sample = 0

    def detect(_frame):
        nonlocal sample
        sample += 1
        return None, faces

    def patches(_gray, face):
        is_left = face[0] < 200
        speaking = is_left == (sample <= 10)
        mouth = np.full((16, 24), 30 * (sample % 2) if speaking else 0, dtype=np.float32)
        return mouth, np.zeros_like(mouth)

    monkeypatch.setattr(speaker_track, "resolve_yunet_model", lambda _root: tmp_path / "mock.onnx")
    monkeypatch.setattr(speaker_track, "_audio_rms_series", lambda *args: np.ones(24))
    monkeypatch.setattr(speaker_track, "_face_patches", patches)
    monkeypatch.setattr(cv2, "FaceDetectorYN", SimpleNamespace(create=lambda *a, **kw: SimpleNamespace(detect=detect)))

    segments = track_reframe(fixture_video[0], 500, 2800, tmp_path)
    assert [part.center_x for part in segments] == [.5, .2, .8]
    assert 1100 <= segments[-1].start_ms <= 1800


def test_render_follows_crop_expression_without_snapping(tmp_path):
    source = tmp_path / "two-colors.mp4"
    output = tmp_path / "tracked.mp4"
    ffmpeg(
        "-f", "lavfi", "-i", "color=black:s=640x360:r=30:d=3",
        "-vf", "drawbox=x=320:y=0:w=320:h=360:color=red:t=fill",
        "-c:v", "libx264", "-threads", "2", str(source),
    )
    expr = crop_x_expression([
        CropSegment(0, 1500, 0.15),
        CropSegment(1500, 3000, 0.85, pan_ms=220),
    ])
    doc = Document(aspect="9:16", layers=[Layer(id="video", kind="video")]).model_dump()
    render(source, output, lambda: None, 0, 3000, doc, {}, crop_x_expr=expr)
    facts = probe(output, lambda: None)
    assert facts.width == 720
    assert facts.height == 1280
    assert abs(facts.duration_ms - 3000) <= 200
    red_at_center = [
        ffmpeg("-ss", timestamp, "-i", str(output), "-vf", "crop=2:2",
               "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-")[0]
        for timestamp in ("1.533", "1.800")
    ]
    assert red_at_center[0] < 30 and red_at_center[1] > 200


def test_track_reframe_falls_back_to_center_without_faces(tmp_path, fixture_video, monkeypatch):
    # Provide a dummy path when no real model exists so test stays offline and deterministic.
    monkeypatch.setenv("CLIPPO_YUNET_MODEL", str(tmp_path / "missing.onnx"))
    segments = track_reframe(fixture_video[0], 0, 2000, tmp_path)
    assert segments == [CropSegment(0, 2000, 0.5)]
    assert track_reframe(fixture_video[0], 0, 2000, tmp_path, fallback_x=1) == [
        CropSegment(0, 2000, 1),
    ]

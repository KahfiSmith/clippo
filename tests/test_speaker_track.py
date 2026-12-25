"""Tests for automatic active-speaker tracking and dynamic FFmpeg crop expressions."""

from pathlib import Path

from clippo.editor import Document, Layer
from clippo.editor_render import render
from clippo.speaker_track import (
    CropSegment,
    choose_speaker_segments,
    crop_x_expression,
    track_active_speaker,
)
from clippo.media import probe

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


def test_render_accepts_dynamic_crop_expression(tmp_path, fixture_video):
    output = tmp_path / "tracked.mp4"
    expr = crop_x_expression([
        CropSegment(0, 1500, 0.15),
        CropSegment(1500, 3000, 0.85),
    ])
    doc = Document(aspect="9:16", layers=[Layer(id="video", kind="video")]).model_dump()
    render(fixture_video[0], output, lambda: None, 0, 3000, doc, {}, crop_x_expr=expr)
    facts = probe(output, lambda: None)
    assert facts.width == 720
    assert facts.height == 1280
    assert abs(facts.duration_ms - 3000) <= 200


def test_track_active_speaker_falls_back_to_center_without_faces(tmp_path, fixture_video, monkeypatch):
    # Provide a dummy path when no real model exists so test stays offline and deterministic.
    monkeypatch.setenv("CLIPPO_YUNET_MODEL", str(tmp_path / "missing.onnx"))
    segments = track_active_speaker(fixture_video[0], 0, 2000, tmp_path)
    assert segments == [CropSegment(0, 2000, 0.5)]

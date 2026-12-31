"""Tests for YouTube segment clip enqueueing, validation, and worker pipeline."""

import json
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from clippo import providers, youtube_clip, youtube_generator
from clippo.api import create_app
from clippo.db import Export, Job, YouTubeClipMedia, open_engine
from clippo.media import MediaError
from clippo.storage import Settings
from clippo.worker import claim_job, require_lease, update_lease

from test_m1 import ffmpeg, fixture_video

ROOT = Path(__file__).resolve().parents[1]


def _setup_youtube(tmp_path: Path, monkeypatch):
    settings = Settings(tmp_path / "storage", ROOT / "apps/web/build")
    monkeypatch.setenv("CLIPPO_STORAGE", str(settings.root))
    config = Config(ROOT / "apps/backend/alembic.ini")
    command.upgrade(config, "head")
    app = create_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    token = client.get("/api/v1/session").json()["nonce"]
    auth = {"Origin": "http://127.0.0.1:8765", "X-Clippo-Nonce": token}
    project = client.post("/api/v1/projects/youtube", json={"url": "https://youtu.be/abcdefghijk"}, headers=auth).json()
    source_id = client.get(f"/api/v1/projects/{project['id']}").json()["source"]["id"]
    return settings, open_engine(settings), client, auth, project["id"], source_id


def test_download_command_enforces_no_bypass_and_validates_bounds(tmp_path):
    cmd = youtube_clip.download_command("/usr/bin/yt-dlp", "abcdefghijk", 10_000, 25_000, tmp_path / "seg.mp4", "bv*+ba/b")
    assert "--no-playlist" in cmd
    assert "--no-cookies-from-browser" in cmd
    assert "--remote-components" in cmd
    assert "ejs:github" in cmd
    assert "https://www.youtube.com/watch?v=abcdefghijk" in cmd
    assert "*10.000-25.000" in cmd

    with pytest.raises(MediaError, match="Invalid YouTube video ID"):
        youtube_clip.download_segment("../bad", 0, 1000, tmp_path / "seg.mp4", lambda: None, binary="/usr/bin/yt-dlp")
    with pytest.raises(MediaError, match="10 minutes"):
        youtube_clip.download_segment("abcdefghijk", 0, 11 * 60 * 1000, tmp_path / "seg.mp4", lambda: None, binary="/usr/bin/yt-dlp")


@pytest.mark.parametrize(("errors", "message"), [
    ([b"ERROR: Sign in to confirm your age"], "requires sign-in"),
    ([b"ERROR: You have requested downloading the video partially, but ffmpeg is not installed"], "installed yt-dlp and FFmpeg"),
    ([b"HTTP Error 429: Too Many Requests"], "rate limiting"),
    ([b"HTTP Error 403: Forbidden", b"Requested format is not available"], "HTTP 403"),
    ([b"page fetch failed", b"Connection reset by peer"], "Check your network"),
])
def test_download_reports_useful_failure_and_cleans_partials(tmp_path, monkeypatch, caplog, errors, message):
    caplog.set_level("INFO", logger=youtube_clip.__name__)
    attempts = []
    output = tmp_path / "segment.mp4"

    def run_download(cmd, deadline, heartbeat):
        candidate = Path(cmd[cmd.index("-o") + 1])
        candidate.write_bytes(b"partial")
        attempts.append(candidate)
        return 1, errors[len(attempts) - 1] + b" https://example.invalid/private-stream"

    monkeypatch.setattr(youtube_clip, "_run_download", run_download)
    with pytest.raises(MediaError, match=message) as failure:
        youtube_clip.download_segment("abcdefghijk", 0, 1000, output, lambda: None, binary="yt-dlp")
    assert len(attempts) == len(errors)
    assert len(set(attempts)) == len(errors)
    assert list(tmp_path.iterdir()) == []
    assert "private-stream" not in str(failure.value)
    assert "private-stream" not in caplog.text


@pytest.mark.parametrize(("layout", "fallback", "anchor"), [
    ("left", "center", 0), ("center", "center", .5), ("right", "center", 1),
    ("auto", "right", 1), ("auto", "center", .5), ("person", "left", 0), ("split-left", "right", .5),
])
def test_generation_document_anchors(layout, fallback, anchor):
    options = youtube_generator.GenerateInput(
        request_id=uuid4(), clips=[{"name": "Framing", "start_ms": 0, "end_ms": 2000}],
        layout=layout, speaker_fallback=fallback,
    )
    document = youtube_generator.document_for(options)
    assert document.layers[0].anchor_x == anchor
    assert len(document.layers) == (2 if layout == "split-left" else 1)


def test_youtube_clips_endpoint_validates_and_is_idempotent(tmp_path, monkeypatch):
    _, engine, client, auth, _, source_id = _setup_youtube(tmp_path, monkeypatch)
    monkeypatch.setattr(youtube_generator, "yt_dlp_path", lambda: "/usr/bin/yt-dlp")
    monkeypatch.setattr(youtube_generator, "asr_available", lambda: True)
    monkeypatch.delenv("CLIPPO_ASR_MODEL", raising=False)

    too_long = client.post(f"/api/v1/sources/{source_id}/youtube/clips", headers=auth, json={
        "request_id": str(uuid4()),
        "clips": [{"name": "Long", "start_ms": 0, "end_ms": 11 * 60 * 1000}],
    })
    assert too_long.status_code == 422

    bad_model = client.post(f"/api/v1/sources/{source_id}/youtube/clips", headers=auth, json={
        "request_id": str(uuid4()),
        "clips": [{"name": "Clip", "start_ms": 1000, "end_ms": 5000}],
        "captions": {"whisper_model": "../escape"},
    })
    assert bad_model.status_code == 422
    assert bad_model.json()["code"] == "invalid_model"

    req_id = str(uuid4())
    payload = {
        "request_id": req_id,
        "clips": [{"name": "Moment 1", "start_ms": 1500, "end_ms": 4500}],
        "layout": "person",
        "speaker_fallback": "left",
        "aspect": "9:16",
        "captions": {"whisper_model": "tiny", "effect": "static", "background_opacity": 0},
    }
    first = client.post(f"/api/v1/sources/{source_id}/youtube/clips", headers=auth, json=payload)
    assert first.status_code == 202, first.text
    retry = client.post(f"/api/v1/sources/{source_id}/youtube/clips", headers=auth, json=payload)
    assert retry.status_code == 202
    assert retry.json()[0]["id"] == first.json()[0]["id"]

    with Session(engine) as db:
        job = db.query(Job).one()
        assert job.kind == "youtube_clip"
        assert job.config["video_id"] == "abcdefghijk"
        assert job.config["layout"] == "person"
        assert db.query(Export).one().document["layers"][0]["anchor_x"] == 0
        assert job.config["captions"]["whisper_model"] == "tiny"


def test_process_youtube_clip_downloads_transcribes_and_publishes_mp4(tmp_path, monkeypatch, fixture_video):
    settings, engine, client, auth, project_id, source_id = _setup_youtube(tmp_path, monkeypatch)
    monkeypatch.setattr(youtube_generator, "yt_dlp_path", lambda: "/usr/bin/yt-dlp")
    monkeypatch.setattr(youtube_generator, "asr_available", lambda: True)
    monkeypatch.setattr(youtube_clip, "asr_available", lambda: True)
    monkeypatch.delenv("CLIPPO_ASR_MODEL", raising=False)

    sample = tmp_path / "with-audio.mp4"
    ffmpeg(
        "-i", str(fixture_video[0]),
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-map", "0:v:0", "-map", "1:a:0", "-shortest",
        "-c:v", "copy", "-c:a", "aac", str(sample),
    )
    audio_only = tmp_path / "audio-only.mp4"
    ffmpeg("-i", str(sample), "-vn", "-c:a", "copy", str(audio_only))

    attempts = []

    def fake_download(cmd, deadline, heartbeat):
        assert cmd[-1] == "https://www.youtube.com/watch?v=abcdefghijk"
        assert cmd[cmd.index("--download-sections") + 1] == "*1.000-4.000"
        candidate = Path(cmd[cmd.index("-o") + 1])
        attempts.append((cmd[cmd.index("-f") + 1], candidate, deadline))
        if len(attempts) == 1:
            shutil.copyfile(audio_only, candidate)
            candidate.with_suffix(".mp4.part").write_bytes(b"partial")
            return 0, b""
        assert not attempts[0][1].parent.exists()
        shutil.copyfile(sample, candidate)
        return 0, b""

    def fake_run_media(args, heartbeat, timeout):
        assert "clippo.asr_engine" in args
        assert args[-4] == "tiny" and args[-2:] == ["--language", "id"]
        return json.dumps({
            "schema_version": 1,
            "segments": [{
                "start_ms": 200,
                "end_ms": 1400,
                "words": [{"text": "hello", "start_ms": 200, "end_ms": 1400}],
            }],
        }).encode()

    monkeypatch.setattr(youtube_clip, "yt_dlp_path", lambda: "/usr/bin/yt-dlp")
    monkeypatch.setattr(youtube_clip, "_run_download", fake_download)
    monkeypatch.setattr(youtube_clip, "run_media", fake_run_media)

    response = client.post(f"/api/v1/sources/{source_id}/youtube/clips", headers=auth, json={
        "request_id": str(uuid4()),
        "clips": [{"name": "YT clip", "start_ms": 1000, "end_ms": 4000}],
        "layout": "center",
        "aspect": "9:16",
        "title_overlay": {"text": "A short title", "position": "center", "background_style": "compact", "size": 32},
        "captions": {
            "whisper_model": "tiny", "language": "id", "effect": "animotion", "font_id": "builtin-fredoka-bold",
            "fill": "#FFF9ED", "active": "#FF704D", "stroke": "#1E1B18", "stroke_width": 6,
        },
    })
    assert response.status_code == 202, response.text

    claim = claim_job(engine)
    assert claim.kind == "youtube_clip"
    youtube_clip.process_youtube_clip(engine, settings, claim, update_lease, require_lease)

    assert [fmt for fmt, _, _ in attempts] == [youtube_clip.PRIMARY_FORMAT, youtube_clip.HLS_FORMAT]
    assert attempts[0][2] == attempts[1][2]
    assert all(not candidate.parent.exists() for _, candidate, _ in attempts)

    project = client.get(f"/api/v1/projects/{project_id}").json()
    export = project["exports"][0]
    assert export["job"]["state"] == "succeeded"
    assert export["asset_id"] is not None
    assert export["subtitles_editable"]
    with Session(engine) as db:
        layer = db.query(Export).one().document["layers"][-1]
        assert layer["background_style"] == "compact" and layer["size"] == 32
        media = db.get(YouTubeClipMedia, export["clip_id"])
        segment = settings.media_path("segments", media.asset_id)
        assert segment.is_file()
    downloaded = client.get(f"/api/v1/assets/{export['asset_id']}/content?download=true")
    assert downloaded.status_code == 200
    assert len(downloaded.content) > 1000

    route = f"/api/v1/exports/{export['id']}/subtitles"
    subtitles = client.get(route).json()
    assert subtitles["revision"] == 1 and subtitles["edits"] == {}
    assert subtitles["cues"][0]["words"] == [{"text": "hello", "start_ms": 200, "end_ms": 1400}]
    edit = {"text": "corrected", "start_ms": 200, "end_ms": 1400}
    payload = {"expected_revision": 1, "edits": {"0.0": edit}, "offset_ms": -300}
    bad = client.post(route, headers=auth, json={**payload, "edits": {"0.1": edit}})
    assert bad.status_code == 422
    correction = client.post(route, headers=auth, json=payload)
    assert correction.status_code == 202, correction.text
    revised = correction.json()
    assert revised["revision"] == 2 and revised["id"] != export["id"]
    replay = client.post(route, headers=auth, json=payload)
    assert replay.json()["id"] == revised["id"]
    stale = client.post(route, headers=auth, json={**payload, "edits": {"0.0": {**edit, "text": "stale"}}})
    assert stale.status_code == 409

    def unexpected(*args):
        pytest.fail("A subtitle correction must not download or transcribe again.")

    painted = []
    painter = youtube_clip.Painter

    def record_words(words, *args):
        painted.extend((word.text, word.start, word.end) for word in words)
        return painter(words, *args)

    monkeypatch.setattr(youtube_clip, "download_segment", unexpected)
    monkeypatch.setattr(youtube_clip, "run_media", unexpected)
    monkeypatch.setattr(youtube_clip, "Painter", record_words)
    youtube_clip.process_youtube_clip(engine, settings, claim_job(engine), update_lease, require_lease)
    assert painted == [("corrected", 0, 1100)]
    output = client.get(f"/api/v1/exports/{revised['id']}").json()
    assert output["job"]["state"] == "succeeded" and output["asset_id"] != export["asset_id"]
    revised_route = f"/api/v1/exports/{revised['id']}/subtitles"
    saved = client.get(revised_route).json()
    assert saved["edits"]["0.0"]["text"] == "corrected" and saved["offset_ms"] == -300
    assert client.get(route).json()["edits"] == {}
    assert list((settings.root / "segments").iterdir()) == [segment]

    offset_only = client.post(revised_route, headers=auth, json={"expected_revision": 2, "edits": saved["edits"], "offset_ms": 100})
    assert offset_only.status_code == 202 and offset_only.json()["revision"] == 3
    painted.clear()
    youtube_clip.process_youtube_clip(engine, settings, claim_job(engine), update_lease, require_lease)
    assert painted == [("corrected", 300, 1500)]

    # Generate with new settings in a new project using the retained clean segment.
    settings.media_path("exports", export["asset_id"]).unlink()
    new_project = client.post("/api/v1/projects/youtube", headers=auth,
                              json={"url": "https://youtu.be/abcdefghijk"}).json()
    new_source = client.get(f"/api/v1/projects/{new_project['id']}").json()["source"]["id"]
    monkeypatch.setattr(youtube_clip, "run_media", fake_run_media)
    regenerated = client.post(f"/api/v1/sources/{new_source}/youtube/clips", headers=auth, json={
        "request_id": str(uuid4()),
        "clips": [{"name": "Reused clip", "start_ms": 1000, "end_ms": 4000}],
        "aspect": "1:1", "captions": {"whisper_model": "tiny", "language": "id", "effect": "single-word-pop"},
    })
    assert regenerated.status_code == 202, regenerated.text
    youtube_clip.process_youtube_clip(engine, settings, claim_job(engine), update_lease, require_lease)
    regenerated_id = regenerated.json()[0]["id"]
    regenerated_result = client.get(f"/api/v1/exports/{regenerated_id}").json()
    assert regenerated_result["job"]["state"] == "succeeded"
    with Session(engine) as db:
        assert db.get(Export, regenerated_id).document["aspect"] == "1:1"
        new_media = db.get(YouTubeClipMedia, regenerated_result["clip_id"])
        new_segment = settings.media_path("segments", new_media.asset_id)
    assert new_segment != segment and new_segment.samefile(segment)

    project_route = f"/api/v1/projects/{project_id}"
    assert client.post(f"{project_route}/trash", headers=auth).status_code == 200
    result = client.request("DELETE", project_route, headers=auth, json={"confirm_name": project["name"]})
    assert result.status_code == 200, result.text
    assert not segment.exists()
    assert new_segment.is_file()

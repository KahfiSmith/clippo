"""Exercise the packaged browser flow and the local API/worker boundaries."""

import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time
from array import array
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from clippo.db import Job, open_engine
from clippo.storage import MAX_UPLOAD, Settings
from clippo.worker import LeaseLost, claim_job, update_lease, work_once

ROOT = Path(__file__).resolve().parents[1]
FPS = 25
START_MS = 1040
END_MS = 2720
FLASH_MS = 2000


def run(*args: str) -> bytes:
    return subprocess.run(args, check=True, timeout=30, stdout=subprocess.PIPE).stdout


def ffmpeg(*args: str) -> bytes:
    return run("ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", *args)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    settings = Settings(tmp_path / "storage", ROOT / "apps/web/build")
    monkeypatch.setenv("CLIPPO_STORAGE", str(settings.root))
    config = Config(ROOT / "apps/backend/alembic.ini")
    command.upgrade(config, "head")
    return settings


@pytest.fixture
def fixture_video(tmp_path):
    output = tmp_path / "known-frames.mp4"
    colors = ["drawbox=x=0:y=0:w=iw:h=32:color=black:t=fill"] + [
        f"drawbox=x={bit * 20}:y=8:w=12:h=12:color=white:t=fill:enable='bitand(n,{1 << bit})'"
        for bit in range(7)
    ]
    colors.append("drawbox=x=200:y=8:w=16:h=16:color=white:t=fill:enable='eq(n,50)'")
    marker = os.getenv("CLIPPO_TEST_AUDIO")
    if marker:
        assert Path(marker).is_file()
        audio = [
            "-i", marker, "-map", "0:v", "-map", "1:a:0",
            "-af", "aresample=48000,adelay=2000:all=1,apad", "-c:a", "aac",
        ]
    else:
        audio = []
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=640x360:r={FPS}:d=4",
           *audio, "-vf", ",".join(colors), "-t", "4", "-c:v", "libx264",
           "-threads", "2", "-pix_fmt", "yuv420p", str(output))
    return output, marker is not None


def headers(client):
    nonce = client.get("/api/v1/session").json()["nonce"]
    return {"Origin": str(client.base_url).rstrip("/"), "X-Clippo-Nonce": nonce}


def upload(client, project_id, payload, auth):
    return client.post(
        f"/api/v1/projects/{project_id}/sources/upload?filename=known-frames.mp4",
        content=payload,
        headers={**auth, "Content-Type": "application/octet-stream"},
    )


def sample_frames(path):
    pixels = ffmpeg(
        "-i", str(path), "-vf", "crop=220:2:0:12", "-an",
        "-c:v", "rawvideo", "-threads", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    )
    ids = [
        sum(1 << bit for bit in range(7) if pixels[offset + bit * 20 + 6] > 160)
        for offset in range(0, len(pixels), 440)
    ]
    flashes = [i for i, offset in enumerate(range(0, len(pixels), 440)) if pixels[offset + 208] > 160]
    return ids, flashes


def audio_onset(path):
    data = array("h", ffmpeg("-i", str(path), "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "-"))
    if sys.byteorder != "little":
        data.byteswap()
    for start in range(0, len(data) - 479, 480):
        if math.sqrt(sum(sample * sample for sample in data[start:start + 480]) / 480) > 300:
            return start // 48
    raise AssertionError("Audio marker was not detected")


def assert_export(path, source, with_audio):
    streams = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)))["streams"]
    assert streams[0]["codec_name"] == "h264"
    assert (streams[0]["width"], streams[0]["height"]) == (640, 360)
    assert [stream["codec_name"] for stream in streams if stream["codec_type"] == "audio"] == (
        ["aac"] if with_audio else []
    )
    ids, flashes = sample_frames(path)
    assert ids == list(range(START_MS * FPS // 1000, END_MS * FPS // 1000))
    assert flashes == [(FLASH_MS - START_MS) * FPS // 1000]
    if with_audio:
        source_onset = audio_onset(source)
        export_onset = audio_onset(path)
        assert abs(source_onset - export_onset - START_MS) <= 20
        print(f"Audio onset source={source_onset} ms, export={export_onset} ms.")
    ffmpeg("-xerror", "-i", str(path), "-f", "null", "-")


def test_api_denials_retry_and_export_snapshot(settings, fixture_video, tmp_path):
    path, with_audio = fixture_video
    engine = open_engine(settings)
    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client:
        auth = headers(client)
        project = {"name": "   Interview   "}
        assert client.post("/api/v1/projects", json=project).status_code == 403
        assert client.post("/api/v1/projects", json=project,
                           headers={**auth, "Origin": "http://example.test"}).status_code == 403
        assert client.get("/api/v1/projects", headers={"Host": "example.test"}).status_code == 403
        assert client.get("/api/v1/projects", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        res = client.post("/api/v1/projects", json=project, headers=auth)
        assert res.status_code == 201
        assert res.json()["name"] == "Interview"
        project_id = res.json()["id"]

        upload_path = f"/api/v1/projects/{project_id}/sources/upload?filename=large.mp4"
        connection = HTTPConnection(client.base_url.host, client.base_url.port, timeout=5)
        try:
            connection.putrequest("POST", upload_path)
            for key, value in {**auth, "Content-Type": "application/octet-stream",
                               "Content-Length": str(MAX_UPLOAD + 1),
                               "Expect": "100-continue"}.items():
                connection.putheader(key, value)
            connection.endheaders()
            assert connection.getresponse().status == 413
        finally:
            connection.close()

        invalid = upload(client, project_id, b"The file is not an MP4.", auth)
        assert invalid.status_code == 202
        assert work_once(engine, settings)
        assert client.get(f"/api/v1/jobs/{invalid.json()['job_id']}").json()["state"] == "failed"

        receipt = upload(client, project_id, path.read_bytes(), auth)
        assert receipt.status_code == 202
        assert upload(client, project_id, path.read_bytes(), auth).status_code == 409
        assert work_once(engine, settings)
        source_id = receipt.json()["source_id"]
        source = client.get(f"/api/v1/sources/{source_id}").json()
        assert source["job"]["state"] == "succeeded", source
        assert source["metadata"]["has_audio"] is with_audio
        assert client.get(f"/api/v1/assets/{source_id}/content").status_code == 404

        preview = client.get(f"/api/v1/assets/{source['proxy_id']}/content", headers={"Range": "bytes=0-15"})
        assert preview.status_code == 206 and len(preview.content) == 16
        path_to_clips = f"/api/v1/sources/{source_id}/clips"
        trim = {"name": "Short clip", "start_ms": START_MS, "end_ms": END_MS}
        assert client.post(path_to_clips, json={**trim, "end_ms": 4001}, headers=auth).status_code == 422
        clip_response = client.post(path_to_clips, json=trim, headers=auth)
        assert clip_response.status_code == 201
        clip_id = clip_response.json()["id"]
        payload = {"clip_id": clip_id, "expected_revision": 1}
        queued = client.post("/api/v1/exports", json=payload, headers=auth)
        assert queued.status_code == 202
        assert client.post("/api/v1/exports", json=payload, headers=auth).json()["id"] == queued.json()["id"]

        editor = f"/api/v1/clips/{clip_id}/editor"
        assert client.put(editor, json={**trim, "start_ms": 0, "expected_revision": 1},
                          headers=auth).json()["revision"] == 2
        assert client.put(editor, json={**trim, "expected_revision": 1}, headers=auth).status_code == 409
        assert client.post("/api/v1/exports", json=payload, headers=auth).status_code == 409
        assert work_once(engine, settings)

        exported = client.get(f"/api/v1/exports/{queued.json()['id']}").json()
        assert exported["job"]["state"] == "succeeded", exported
        assert exported["revision"] == 1
        download = client.get(f"/api/v1/assets/{exported['asset_id']}/content?download=true")
        assert download.status_code == 200
        assert download.headers["Content-Disposition"].startswith("attachment;")
        result = tmp_path / "snapshot.mp4"
        result.write_bytes(download.content)
        assert_export(result, path, with_audio)
    engine.dispose()


def test_interrupted_job_reclaims_lease(settings, fixture_video, tmp_path):
    path, _ = fixture_video
    engine = open_engine(settings)
    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client:
        auth = headers(client)
        project = client.post("/api/v1/projects", json={"name": "Lease recovery"}, headers=auth).json()
        receipt = upload(client, project["id"], path.read_bytes(), auth).json()
        first = claim_job(engine)
        assert first and first.job_id == receipt["job_id"]
        assert claim_job(engine) is None
        with Session(engine) as db, db.begin():
            db.execute(text("UPDATE jobs SET lease_until = 0"))
        with pytest.raises(LeaseLost):
            update_lease(engine, first, stage="verifying")
        assert work_once(engine, settings)
        job = client.get(f"/api/v1/jobs/{first.job_id}").json()
        assert job["state"] == "succeeded", job
        with Session(engine) as db:
            assert db.scalar(select(Job.attempts).where(Job.id == first.job_id)) == 2
    engine.dispose()


def get_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def packaged_app(tmp_path, port, *, with_worker=True):
    url = f"http://127.0.0.1:{port}"
    with (tmp_path / "processes.log").open("ab") as log:
        processes = [
            subprocess.Popen([sys.executable, "-m", "uvicorn", "clippo.api:app", "--host", "127.0.0.1",
                              "--port", str(port), "--log-level", "warning"], stdout=log, stderr=log),
        ]
        if with_worker:
            processes.append(subprocess.Popen([sys.executable, "-m", "clippo.worker"], stdout=log, stderr=log))
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    if httpx.get(f"{url}/api/v1/session", timeout=1).status_code == 200:
                        break
                except httpx.ConnectError:
                    time.sleep(0.1)
            else:
                pytest.fail("Packaged Clippo did not start. See processes.log.")
            yield url
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def test_packaged_browser_import_trim_export_and_restart(settings, fixture_video, tmp_path):
    if not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app to run the packaged browser test.")
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("Install Chromium or set CLIPPO_TEST_CHROME to run the browser test.")
    path, with_audio = fixture_video
    port = get_port()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome)
        page = browser.new_page(accept_downloads=True)
        page.set_default_timeout(15_000)
        with packaged_app(tmp_path, port) as url:
            page.goto(url)
            page.get_by_role("link", name="New project").click()
            page.get_by_label("Project name").fill("Interview highlights")
            page.get_by_role("button", name="Create project").click()
            page.get_by_label("Video file").set_input_files(path)
            page.get_by_role("button", name="Import video").click()
            expect(page.get_by_role("heading", name="Source preview")).to_be_visible()
            page.wait_for_function("document.querySelector('video').readyState >= 1")

            page.get_by_label("Start (s)").fill("1.04")
            page.get_by_label("End (s)").fill("2.72")
            page.get_by_label("Clip name").fill("First cut")
            page.get_by_role("button", name="Save clip").click()
            expect(page.get_by_role("heading", name="Edit clip")).to_be_visible()
            page.get_by_role("button", name="Play selection").click()
            page.wait_for_function("""() => {
                const video = document.querySelector('video');
                return video.paused && Math.abs(video.currentTime - 2.72) < 0.04;
            }""")
            page.get_by_role("button", name="Export MP4").click()
            download_link = page.get_by_role("link", name="Download MP4")
            expect(download_link).to_be_visible()
            with page.expect_download() as downloading:
                download_link.click()
            result = tmp_path / "browser-export.mp4"
            downloading.value.save_as(result)
            assert_export(result, path, with_audio)
            project_url = page.url
            screenshot = os.getenv("CLIPPO_TEST_SCREENSHOT")
            if screenshot:
                page.screenshot(path=screenshot, full_page=True)

        with packaged_app(tmp_path, port):
            page.goto(project_url)
            expect(page.get_by_role("heading", name="Interview highlights")).to_be_visible()
            expect(page.get_by_label("Clip name")).to_have_value("First cut")
            expect(page.get_by_label("Start (s)")).to_have_value("1.04")
            expect(page.get_by_role("link", name="Download MP4")).to_be_visible()
        browser.close()

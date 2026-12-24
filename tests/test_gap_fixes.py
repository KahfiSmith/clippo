"""Project lifecycle, worker status, and a high-resolution media smoke test."""

import os
import shutil

import httpx
import pytest
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text
from sqlalchemy.orm import Session

from clippo.captions import CaptionStyle, Painter, Word, atlas
from clippo.db import open_engine
from clippo.editor_render import render
from clippo.media import probe, validate_output
from clippo.worker import work_once

from test_m1 import ffmpeg, fixture_video, get_port, headers, packaged_app, settings, upload


def test_project_trash_purge_and_measured_worker_progress(settings, fixture_video, tmp_path):
    engine = open_engine(settings)
    try:
        with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client:
            auth = headers(client)
            assert client.get("/api/v1/worker/status").json()["online"] is False
            project = client.post("/api/v1/projects", headers=auth, json={"name": "Before"}).json()
            path = f"/api/v1/projects/{project['id']}"
            assert client.patch(path, headers=auth, json={"name": "Renamed"}).json()["name"] == "Renamed"
            original = fixture_video[0]
            imported = upload(client, project["id"], original.read_bytes(), auth).json()
            assert client.post(f"{path}/trash", headers=auth).status_code == 409
            assert work_once(engine, settings)
            job = client.get(f"/api/v1/jobs/{imported['job_id']}").json()
            assert job["state"] == "succeeded" and job["progress_percent"] == 100
            assert client.get("/api/v1/worker/status").json()["online"] is True
            with Session(engine) as db, db.begin():
                db.execute(text("UPDATE worker_presence SET seen_at=0"))
            assert client.get("/api/v1/worker/status").json()["online"] is False

            source = imported["source_id"]
            transcript = client.post(
                f"/api/v1/sources/{source}/transcripts", params={"filename": "test.srt", "format": "srt"},
                content=b"1\n00:00:00,100 --> 00:00:01,800\nA short transcript for a test.",
                headers={**auth, "Content-Type": "application/octet-stream"},
            ).json()
            clip = client.post(f"/api/v1/sources/{source}/clips", headers=auth,
                               json={"name": "Test", "start_ms": 0, "end_ms": 1500}).json()
            assert transcript["id"] and clip["id"]
            assert client.post(f"/api/v1/sources/{source}/analyses", headers=auth,
                               json={"transcript_id": transcript["id"]}).status_code == 202
            assert work_once(engine, settings)
            assert client.post("/api/v1/exports", headers=auth, json={
                "clip_id": clip["id"], "expected_revision": clip["revision"],
            }).status_code == 202
            assert work_once(engine, settings)

            assert client.request("DELETE", path, headers=auth, json={"confirm_name": "Renamed"}).status_code == 409
            assert client.post(f"{path}/trash", headers=auth).status_code == 200
            assert client.get(path).status_code == 410
            assert client.get("/api/v1/projects").json() == []
            assert client.get("/api/v1/projects?trash=true").json()[0]["name"] == "Renamed"
            assert client.post(f"{path}/restore", headers=auth).status_code == 200
            assert client.get(path).status_code == 200
            assert client.post(f"{path}/trash", headers=auth).status_code == 200
            assert client.request("DELETE", path, headers=auth, json={"confirm_name": "Wrong"}).status_code == 409
            purged = client.request("DELETE", path, headers=auth, json={"confirm_name": "Renamed"})
            assert purged.status_code == 200, purged.text
            assert purged.json() == {"removed": 3, "unavailable": 0}
            assert client.get(path).status_code == 404
            assert not settings.media_path("sources", source, ".upload").exists()
            assert original.is_file()
    finally:
        engine.dispose()


def test_1080p_caption_render_and_monotonic_encoder_progress(tmp_path):
    source = tmp_path / "source.mp4"
    output = tmp_path / "output.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=20:d=2",
           "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", str(source))
    words = [Word("Selamat", 100, 550), Word("datang", 550, 1000), Word("kembali!", 1000, 1600)]
    font = shutil.which("fc-match")
    path = None
    if font:
        import subprocess
        from pathlib import Path

        value = subprocess.run([font, "-f", "%{file}", "Liberation Serif"], check=True,
                               capture_output=True, text=True, timeout=5).stdout
        if value and Path(value).is_file():
            path = Path(value)

    def track(folder, width, height):
        style = CaptionStyle(transcript_id="test", effect="highlight-box")
        painter = Painter(words, style, width, height, path)
        sample = painter.paint(painter.state(800))
        assert isinstance(sample, Image.Image) and sample.getbbox()
        return atlas(painter, 1700, folder, lambda: None)

    progress = []
    render(source, output, lambda: None, 100, 1700,
           {"aspect": "9:16", "layers": [{"kind": "video", "id": "video"}]}, {},
           track, 1080, report=progress.append)
    facts = probe(output, lambda: None)
    assert (facts.width, facts.height) == (1080, 1920)
    validate_output(output, lambda: None, probe(source, lambda: None), 1700)
    assert progress and progress == sorted(set(progress)) and 0 < progress[-1] <= 99


def test_browser_delete_selected_trashed_projects(settings, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")

    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client:
        auth = headers(client)
        paths = {}
        for name in ("One", "Two", "Three", "Active"):
            created = client.post("/api/v1/projects", headers=auth, json={"name": name})
            assert created.status_code == 201
            path = f"/api/v1/projects/{created.json()['id']}"
            paths[name] = path
            if name != "Active":
                assert client.post(f"{path}/trash", headers=auth).status_code == 200

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=chrome)
            page = browser.new_page()
            page.goto(url)
            page.get_by_role("button", name="Open Trash (3)").click()
            select_all = page.get_by_role("checkbox", name="Select all")
            select_all.check()
            expect(page.get_by_role("button", name="Delete selected (3)")).to_be_enabled()
            page.get_by_role("checkbox", name="Three", exact=True).uncheck()
            expect(select_all).to_have_js_property("indeterminate", True)
            page.get_by_role("button", name="Delete selected (2)").click()
            confirm = page.get_by_role("button", name="Confirm permanent deletion")
            expect(confirm).to_be_disabled()
            page.get_by_label("Type DELETE to confirm").fill("delete")
            expect(confirm).to_be_disabled()
            page.get_by_role("button", name="Cancel", exact=True).click()
            assert client.get(paths["One"]).status_code == 410

            page.get_by_role("button", name="Delete selected (2)").click()
            expect(page.get_by_role("heading", name="Permanently delete 2 selected projects?")).to_be_visible()
            assert client.post(f"{paths['Two']}/restore", headers=auth).status_code == 200
            page.get_by_label("Type DELETE to confirm").fill("DELETE")
            confirm.click()
            expect(page.get_by_text("1 project permanently deleted.", exact=True)).to_be_visible()
            expect(page.get_by_role("alert").get_by_text("Two", exact=True)).to_be_visible()
            assert client.get(paths["One"]).status_code == 404
            assert client.get(paths["Two"]).status_code == 200
            assert client.get(paths["Three"]).status_code == 410

            select_all.check()
            page.get_by_role("button", name="Delete selected (1)").click()
            page.get_by_label("Type DELETE to confirm").fill("DELETE")
            confirm.click()
            expect(page.get_by_text("Trash is empty.")).to_be_visible()
            assert client.get(paths["Three"]).status_code == 404
            assert client.get(paths["Active"]).status_code == 200
            browser.close()

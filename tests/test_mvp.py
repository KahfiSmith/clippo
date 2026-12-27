"""Integrated local MVP checks across ranking, editor, captions and exports."""

import json
import os
import shutil
import time
from io import BytesIO

import httpx
import pytest
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import select
from sqlalchemy.orm import Session

from clippo.captions import CaptionStyle, Painter, Word, atlas
from clippo.db import Job, open_engine
from clippo.editor_render import render
from clippo.library_fonts import FONT_DIR
from clippo.providers import youtube_id
from clippo.worker import claim_job, work_once

from test_m1 import ROOT, ffmpeg, fixture_video, get_port, headers, packaged_app, run, settings, upload


def test_reference_allowlist():
    assert youtube_id("https://www.youtube.com/watch?v=abcdefghijk") == "abcdefghijk"
    assert youtube_id("https://youtu.be/abcdefghijk") == "abcdefghijk"
    assert youtube_id("https://www.youtube.com/live/abcdefghijk") == "abcdefghijk"
    assert youtube_id("https://www.youtube.com.example.org/watch?v=abcdefghijk") is None
    assert youtube_id("https://youtube.com@127.0.0.1/watch?v=abcdefghijk") is None


def test_cancel_retry_and_cleanup_preserve_original(settings, fixture_video, tmp_path):
    engine = open_engine(settings)
    port = get_port()
    with packaged_app(tmp_path, port, with_worker=False) as url, httpx.Client(base_url=url) as client:
        auth = headers(client)
        project = client.post("/api/v1/projects", json={"name": "Recovery"}, headers=auth).json()
        receipt = upload(client, project["id"], fixture_video[0].read_bytes(), auth).json()
        id = receipt["job_id"]
        assert claim_job(engine).job_id == id
        cancelled = client.post(f"/api/v1/jobs/{id}/cancel", headers=auth).json()
        assert cancelled["state"] == "cancel_requested", cancelled
        with Session(engine) as db, db.begin():
            db.scalar(select(Job).where(Job.id == id)).lease_until = 0
        assert not work_once(engine, settings)
        assert client.get(f"/api/v1/jobs/{id}").json()["state"] == "cancelled"
        queued = client.post(f"/api/v1/jobs/{id}/retry", headers=auth)
        assert queued.json()["state"] == "queued"
        assert work_once(engine, settings)
        assert client.get(f"/api/v1/jobs/{id}").json()["state"] == "succeeded"

        orphan = settings.media_path("temp", "40000000-0000-4000-8000-000000000001")
        orphan.write_bytes(b"old render")
        os.utime(orphan, (time.time() - 1000, time.time() - 1000))
        proxy_id = client.get(f"/api/v1/sources/{receipt['source_id']}").json()["proxy_id"]
        proxy = settings.media_path("proxies", proxy_id)
        os.utime(proxy, (time.time() - 1000, time.time() - 1000))
        listing = client.get("/api/v1/storage/cleanup").json()
        assert listing["items"] == [{"path": f"temp/{orphan.name}", "bytes": 10}]
        assert client.post("/api/v1/storage/cleanup", headers=auth, json={"stamp": "stale"}).status_code == 409
        assert client.post("/api/v1/storage/cleanup", headers=auth, json={"stamp": listing["stamp"]}).status_code == 200
        assert not orphan.exists() and proxy.exists()
        assert settings.media_path("sources", receipt["source_id"], ".upload").exists()
    engine.dispose()


def test_all_caption_effects_match_composited_frames(tmp_path):
    source = tmp_path / "black.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=1.5", "-c:v", "libx264", str(source))
    font = ROOT / "out/nonexistent.ttf"
    installed = "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf"
    if os.path.isfile(installed):
        from pathlib import Path
        font = Path(installed)
    words = [Word("Halo", 180, 500), Word("dunia!", 500, 1100)]
    for effect in ("static", "word-highlight", "word-pop", "word-reveal", "highlight-box", "animotion", "single-word-pop"):
        out = tmp_path / f"{effect}.mp4"
        style = CaptionStyle(transcript_id="fixture", effect=effect)
        chosen_font = FONT_DIR / "Fredoka-Bold.ttf" if effect == "animotion" else font
        painter = Painter(words, style, 720, 720, chosen_font if chosen_font.is_file() else None)
        def track(folder, width, height):
            assert (width, height) == (720, 720)
            return atlas(painter, 1200, folder, lambda: None)

        render(source, out, lambda: None, 0, 1200,
               {"aspect": "1:1", "layers": [{"kind": "video", "id": "video"}]}, {}, track)
        for frame in (3, 8, 18, 34):
            png = ffmpeg("-i", str(out), "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1",
                         "-pix_fmt", "gray", "-c:v", "png", "-threads:v", "1", "-f", "image2pipe", "-")
            with Image.open(BytesIO(png)) as decoded:
                actual = decoded.point(lambda value: 255 if value > 60 else 0).getbbox()
            layer = painter.paint(painter.state(frame * 1000 // 30))
            black = Image.new("RGBA", layer.size, (0, 0, 0, 255))
            expected = Image.alpha_composite(black, layer).convert("L").point(
                lambda value: 255 if value > 60 else 0).getbbox()
            if expected is None:
                assert actual is None, (effect, frame, actual)
            else:
                assert actual and max(abs(a - b) for a, b in zip(actual, expected)) <= 4, (
                    effect, frame, actual, expected)


def test_single_word_pop_centers_each_timed_word_and_leaves_gaps_blank():
    style = CaptionStyle(transcript_id="fixture", effect="single-word-pop", y=.5)
    painter = Painter(
        [Word("Ini", 100, 450), Word("contohnya", 450, 900), Word("pas.", 1050, 1450)],
        style, 720, 1280, FONT_DIR / "Fredoka-Bold.ttf",
    )
    assert [len(group) for group in painter.groups] == [1, 1, 1]
    assert [painter.state(ms)[0] for ms in (99, 100, 449, 450, 899, 900, 1049, 1050)] == [-1, 0, 0, 1, 1, -1, -1, 2]
    assert painter.paint(painter.state(975)).getbbox() is None

    for timestamp in (110, 210, 410, 455, 560, 750, 1150):
        bounds = painter.paint(painter.state(timestamp)).getbbox()
        assert bounds is not None
        left, top, right, bottom = bounds
        assert abs((left + right) / 2 - 360) <= 2
        assert abs((top + bottom) / 2 - 640) <= 2

    assert painter.state(210)[2] > painter.state(110)[2]
    assert painter.state(410)[2] == 0


def test_animotion_pop_palette_and_short_pause():
    style = CaptionStyle(
        transcript_id="fixture", effect="animotion", fill="#FFF9ED",
        active="#FF704D", stroke="#1E1B18", stroke_width=6, size=42,
    )
    painter = Painter(
        [Word("Halo!", 100, 400), Word("Dunia", 600, 900)],
        style, 720, 1280, FONT_DIR / "Fredoka-Bold.ttf",
    )
    active = painter.state(150)
    assert active == (0, 0, 10)
    assert painter.state(500) == (0, -1, 0)
    assert painter.state(600) == (1, 0, 10)
    assert painter.state(1080) == (-1, -1, 0)
    assert (255, 112, 77, 255) in {color for _, color in painter.paint(active).getcolors(10_000)}
    pause_colors = {color for _, color in painter.paint(painter.state(500)).getcolors(10_000)}
    assert {(255, 249, 237, 255), (30, 27, 24, 255)} <= pause_colors


def test_browser_podcast_to_batch_export(settings, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")
    source = tmp_path / "podcast.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=15:d=55", "-c:v", "libx264", "-threads", "2", str(source))
    transcript = "\n\n".join(
        f"{i + 1}\n00:00:{i * 5:02},000 --> 00:00:{i * 5 + 4:02},000\n"
        "Kenapa podcast pendidikan membutuhkan kebiasaan baru dan contoh?"
        for i in range(11)
    ).encode()
    port = get_port()
    project_url = ""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.set_default_timeout(20_000)
        with packaged_app(tmp_path, port) as url:
            page.goto(url)
            page.get_by_role("button", name="Local MP4").click()
            page.get_by_label("Video file").set_input_files(source)
            page.get_by_role("button", name="Import video").click()
            page.get_by_role("link", name="Project details").click()
            expect(page.get_by_role("heading", name="Source preview")).to_be_visible(timeout=20_000)
            project_url = page.url
            page.get_by_label("Transcript file").set_input_files({"name": "podcast.srt", "mimeType": "text/plain", "buffer": transcript})
            page.get_by_role("button", name="Import transcript").click()
            expect(page.get_by_text("Estimated timing", exact=True)).to_be_visible()
            page.get_by_role("button", name="Refresh transcripts").click()
            page.get_by_label("Minimum score").fill("0")
            page.get_by_role("button", name="Find clips").click()
            accept = page.get_by_role("button", name="Accept as clip").first
            expect(accept).to_be_visible(timeout=20_000)
            candidate_preview = page.get_by_role("button", name="Preview 00:", exact=False).first
            end_stamp = candidate_preview.inner_text().split("–")[1].strip()
            minute, seconds = end_stamp.split(":")
            stop = int(minute) * 60 + float(seconds)
            page.locator("video").evaluate("video => video.playbackRate = 16")
            candidate_preview.click()
            page.wait_for_function(
                """end => {
                    const video = document.querySelector('video');
                    return video.paused && Math.abs(video.currentTime - end) < .06;
                }""", arg=stop,
            )
            accept.click()
            page.get_by_role("link", name="Open editor").last.click()

            expect(page.get_by_role("heading", name="Clip settings")).to_be_visible()
            page.get_by_label("Source start (s)").fill("0")
            page.get_by_label("Source start (s)").press("Tab")
            page.get_by_label("Source end (s)").fill("2.5")
            page.get_by_label("Source end (s)").press("Tab")
            source_id = page.request.get(project_url.replace("/projects/", "/api/v1/projects/")).json()["source"]["id"]
            storyboard = page.request.get(f"{url}/api/v1/sources/{source_id}/storyboard")
            assert storyboard.ok
            with Image.open(BytesIO(storyboard.body())) as strip:
                assert strip.size == (1024, 72)

            trim = page.get_by_role("button", name="Drag trim end")
            trim.scroll_into_view_if_needed()
            grip = trim.bounding_box()
            x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 22, y, steps=4)
            page.mouse.up()
            assert float(page.get_by_label("Source end (s)").input_value()) > 2.5
            page.get_by_role("button", name="Undo").click()
            expect(page.get_by_label("Source end (s)")).to_have_value("2.5")

            page.get_by_role("button", name="Add text").click()
            move = page.get_by_role("button", name="Drag selected layer")
            move.scroll_into_view_if_needed()
            grip = move.bounding_box()
            x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 14, y, steps=4)
            page.mouse.up()
            assert float(page.get_by_label("Left (%)").input_value()) > 10
            page.get_by_label("Overlay text").fill("Podcast clip")
            page.get_by_label("Overlay text").press("Tab")
            page.get_by_role("button", name="Undo").click()
            expect(page.get_by_label("Overlay text")).to_have_value("Your text")
            page.get_by_role("button", name="Redo").click()
            expect(page.get_by_label("Overlay text")).to_have_value("Podcast clip")
            page.get_by_label("Caption effect").select_option("word-pop")
            expect(page.get_by_text("Saved", exact=True)).to_be_visible()
            page.get_by_label("Save as template").fill("My Podcast")
            page.get_by_role("button", name="Save template").click()
            expect(page.get_by_text("Template saved.")).to_be_visible()
            page.get_by_role("link", name="← Project", exact=True).click()
            page.get_by_role("button", name="New clip").click()
            page.get_by_label("Clip name").fill("Second cut")
            page.get_by_label("Start (s)").fill("0")
            page.get_by_label("End (s)").fill("2")
            page.get_by_role("button", name="Save clip").click()
            batch = page.locator("section", has=page.get_by_role("heading", name="Batch actions"))
            batch.get_by_label("Second cut").check()
            batch.get_by_label("Suggested clip", exact=False).first.check()
            batch.get_by_role("combobox", name="Template").select_option(label="My Podcast · v1")
            batch.get_by_role("button", name="Preview template").click()
            expect(batch.get_by_text("Second cut · 9:16", exact=False)).to_be_visible()
            expect(batch.get_by_role("img", name="Rendered template preview")).to_be_visible()
            batch.get_by_role("button", name="Apply template").click()
            expect(batch.get_by_text("Applied template to 2 clips.")).to_be_visible()
            batch.get_by_role("button", name="Export selected").click()
            page.get_by_role("link", name="Exports", exact=True).click()
            downloads = page.get_by_role("link", name="Download MP4")
            expect(downloads).to_have_count(2, timeout=50_000)
            for index in range(2):
                with page.expect_download() as download:
                    downloads.nth(index).click()
                file = tmp_path / f"clip-{index}.mp4"
                download.value.save_as(file)
                streams = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(file)))["streams"]
                assert (streams[0]["codec_name"], streams[0]["width"], streams[0]["height"]) == ("h264", 720, 1280)
                ffmpeg("-xerror", "-i", str(file), "-f", "null", "-")
        with packaged_app(tmp_path, port):
            page.goto(project_url)
            expect(page.get_by_role("heading", name="podcast", exact=True)).to_be_visible()
            expect(page.get_by_role("link", name="Download MP4")).to_have_count(2)
        browser.close()


def test_portable_template_and_backup(settings, fixture_video, tmp_path):
    from clippo.backup import create, restore, verify

    engine = open_engine(settings)
    port = get_port()
    with packaged_app(tmp_path, port, with_worker=False) as url, httpx.Client(base_url=url) as client:
        auth = headers(client)
        project = client.post("/api/v1/projects", headers=auth, json={"name": "Backup test"}).json()
        receipt = upload(client, project["id"], fixture_video[0].read_bytes(), auth).json()
        assert work_once(engine, settings)
        image = BytesIO()
        Image.new("RGBA", (12, 12), (255, 130, 0, 255)).save(image, format="PNG")
        binary = {**auth, "Content-Type": "application/octet-stream"}
        asset = client.post("/api/v1/library/images?filename=icon.png", headers=binary, content=image.getvalue()).json()
        template = client.post("/api/v1/templates", headers=auth, json={
            "name": "Portable",
            "layout": {
                "aspect": "9:16",
                "layers": [{"id": "base", "kind": "video"},
                           {"id": "icon", "kind": "image", "asset_id": asset["id"]}],
                "caption_style": {"effect": "animotion", "font_id": "builtin-fredoka-bold"},
            },
        })
        assert template.status_code == 201, template.text
        template_id = template.json()["id"]
        source_id = receipt["source_id"]
        first, second = (
            client.post(f"/api/v1/sources/{source_id}/clips", headers=auth, json={
                "name": name, "start_ms": 0, "end_ms": 2000
            }).json() for name in ("First", "Second")
        )
        stale = client.post(f"/api/v1/templates/{template_id}/apply", headers=auth, json={
            "clips": [{"clip_id": first["id"], "expected_revision": 1},
                      {"clip_id": second["id"], "expected_revision": 2}]
        })
        assert stale.status_code == 409
        assert client.get(f"/api/v1/clips/{first['id']}/editor").json()["revision"] == 1
        bundle = client.get(f"/api/v1/templates/{template_id}/bundle")
        assert bundle.status_code == 200
        restored = client.post("/api/v1/templates/bundle", headers=binary, content=bundle.content)
        assert restored.status_code == 201, restored.text
        assert restored.json()["layout"]["caption_style"]["font_id"] == "builtin-fredoka-bold"
        new_id = restored.json()["layout"]["layers"][1]["asset_id"]
        assert new_id != asset["id"]
        assert client.get(f"/api/v1/library/{new_id}/content").content == client.get(
            f"/api/v1/library/{asset['id']}/content").content
        saved = tmp_path / "backup"
        target = tmp_path / "restore"
        create(settings, saved)
        assert len(verify(saved)) == 5
        restore(saved, target)
        assert (target / "sources" / f"{receipt['source_id']}.upload").is_file()
        with pytest.raises(ValueError, match="new directory"):
            restore(saved, target)
    engine.dispose()

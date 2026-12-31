"""Verify YouTube timestamp review and rendering with authorized local media."""

import json
import os
import re
import shutil
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from PIL import Image, ImageStat
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session

from clippo.captions import CaptionStyle, Painter, Word
from clippo.db import Export, Job, open_engine
from clippo.editor import Layer
from clippo.editor_render import graphics_file
from clippo.providers import asr_available
from clippo.title_text import TitleFont
from clippo.worker import claim_job, work_once
from clippo.youtube_generator import GenerateInput, document_for
from clippo.youtube_heatmap import heatmap_moments, video_metadata

from test_m1 import ffmpeg, fixture_video, get_port, headers, packaged_app, settings


def attach_reference(client, project_route, file, auth):
    return client.post(
        f"{project_route}/sources/upload",
        params={"filename": file.name, "matched_reference": "true"},
        headers={**auth, "Content-Type": "application/octet-stream"},
        content=file.read_bytes(),
    )


def test_youtube_project_validates_url_and_can_be_purged(settings, tmp_path):
    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client:
        auth = headers(client)
        route = "/api/v1/projects/youtube"
        response = client.post(route, headers=auth, json={"url": "https://youtube.com.example.org/watch?v=abcdefghijk"})
        assert response.status_code == 422
        created = client.post(route, headers=auth, json={"url": "https://youtu.be/abcdefghijk?t=40"})
        assert created.status_code == 201, created.text
        project = created.json()
        project_url = f"/api/v1/projects/{project['id']}"
        source = client.get(project_url).json()["source"]
        assert source["youtube"]["watch_url"] == "https://www.youtube.com/watch?v=abcdefghijk"
        assert source["proxy_id"] is source["job"] is None
        assert client.get("/api/v1/jobs").json() == []

        upload = client.post(
            f"{project_url}/sources/upload?filename=test.mp4",
            headers={**auth, "Content-Type": "application/octet-stream"},
            content=b"test",
        )
        assert upload.status_code == 422
        assert upload.json()["code"] == "confirm_reference"
        assert client.post(f"{project_url}/trash", headers=auth).status_code == 200
        purged = client.request("DELETE", project_url, headers=auth, json={"confirm_name": project["name"]})
        assert purged.status_code == 200, purged.text
        assert purged.json() == {"removed": 0, "unavailable": 0}


def test_browser_youtube_timestamps_then_attach_and_edit(settings, fixture_video, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")
    source = tmp_path / "matching.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=15:d=55", "-c:v", "libx264", "-threads", "2", str(source))
    transcript = "\n\n".join(
        f"{i + 1}\n00:00:{i * 5:02},000 --> 00:00:{i * 5 + 4:02},000\n"
        "Kenapa podcast pendidikan membutuhkan kebiasaan baru dan contoh?"
        for i in range(11)
    ).encode()

    with packaged_app(tmp_path, get_port()) as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.set_default_timeout(20_000)
        page.route("https://i.ytimg.com/**", lambda intercepted: intercepted.abort())
        page.goto(url)
        page.route("**/youtube/moments?seconds=45&limit=1", lambda intercepted: intercepted.fulfill(
            json={"status": "no_markers", "moments": []},
        ))
        expect(page.get_by_label("Project name")).to_have_count(0)
        page.get_by_label("YouTube URL").fill("https://youtu.be/abcdefghijk")
        page.get_by_label("Ratio", exact=True).select_option("1:1")
        expect(page.get_by_label("Ratio", exact=True)).to_have_value("1:1")
        page.get_by_role("button", name="Scan heatmap").click()
        expect(page.get_by_role("link", name="Watch source on YouTube")).to_be_visible()
        page.get_by_role("link", name="Projects", exact=True).click()
        page.get_by_role("link", name="YouTube abcdefghijk", exact=False).click()
        page.get_by_text("Transcript tools", exact=True).click()
        page.get_by_label("Transcript file").set_input_files(
            {"name": "podcast.srt", "mimeType": "text/plain", "buffer": transcript},
        )
        page.get_by_role("button", name="Import transcript").click()
        page.get_by_label("Minimum score").fill("0")
        page.get_by_role("button", name="Find clips").click()
        link = page.get_by_role("link", name="Open on YouTube", exact=True).first
        expect(link).to_be_visible()
        href = link.get_attribute("href")
        assert urlsplit(href).netloc == "www.youtube.com"
        assert parse_qs(urlsplit(href).query)["v"] == ["abcdefghijk"]
        assert urlsplit(href).path == "/watch"
        expect(link).to_have_attribute("target", "_blank")
        expect(page.locator("video")).to_have_count(0)
        expect(page.get_by_role("button", name="Accept as clip")).to_have_count(0)

        with httpx.Client(base_url=url) as client:
            auth = headers(client)
            project_route = page.url.removeprefix(url).replace("/projects/", "/api/v1/projects/")
            source_id = client.get(project_route).json()["source"]["id"]
            runs = client.get(f"/api/v1/sources/{source_id}/analyses").json()
            results = client.get(f"/api/v1/analyses/{runs[0]['id']}/candidates").json()
            first = results["candidates"][0]
            assert parse_qs(urlsplit(href).query)["t"] == [f"{first['start_ms'] // 1000}s"]
            review = client.patch(f"/api/v1/candidates/{first['id']}", headers=auth, json={"action": "accept"})
            assert review.status_code == 409

            expect(page.get_by_label("Video file")).to_have_count(0)
            expect(page.get_by_role("button", name="Generate clips")).to_be_disabled()
            page.get_by_role("button", name="Add to moments").first.click()
            expect(page.get_by_role("button", name="Copy timestamp")).to_be_visible()
            page.get_by_text("Advanced styling", exact=True).click()
            page.get_by_label("Subtitle source", exact=True).select_option(label="podcast.srt")

            mismatch = attach_reference(client, project_route, fixture_video[0], auth)
            assert mismatch.status_code == 202, mismatch.text
            page.reload()
            expect(page.get_by_text("The uploaded video ends before the end", exact=False)).to_be_visible()
            expect(page.get_by_label("Video file")).to_have_count(0)

            attached = attach_reference(client, project_route, source, auth)
            assert attached.status_code == 202, attached.text
            page.reload()
            expect(page.get_by_text("Source preview and manual trim", exact=True)).to_be_visible(timeout=20_000)
            assert client.get(project_route).json()["source"]["id"] == source_id
            page.get_by_text("Transcript tools", exact=True).click()
            expect(link).to_have_attribute("href", href)

        page.get_by_role("button", name="Accept as clip").first.click()
        page.get_by_role("link", name="Open editor").last.click()
        expect(page.get_by_role("heading", name="Clip settings")).to_be_visible()
        expect(page.get_by_label("Source start (s)")).to_have_value(str(first["start_ms"] / 1000).removesuffix(".0"))
        expect(page.get_by_label("Source end (s)")).to_have_value(str(first["end_ms"] / 1000).removesuffix(".0"))
        browser.close()


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct-markers", "wrapped-markers"])
def test_public_heatmap_ranks_and_bounds_moments(wrapped):
    markers = [
        {"startMillis": "25000", "durationMillis": "5000", "intensityScoreNormalized": .95},
        {"startMillis": "30000", "durationMillis": "5000", "intensityScoreNormalized": .9},
        {"startMillis": "90000", "durationMillis": "5000", "intensityScoreNormalized": .8},
        {"startMillis": "120000", "durationMillis": "5000", "intensityScoreNormalized": .1},
        {"startMillis": "-1", "durationMillis": "5000", "intensityScoreNormalized": 1},
    ]
    markers.extend([{"kind": "chapter"}, {"heatMarkerRenderer": None}])
    rows = [{"heatMarkerRenderer": item} for item in markers] if wrapped else markers
    video_data = {"markers": rows, "markersMetadata": {}}
    moments = heatmap_moments(json.dumps(video_data), 15_000)
    assert [(item.start_ms, item.end_ms, item.score) for item in moments] == [
        (20_000, 35_000, .95), (85_000, 100_000, .8),
    ]
    padded = heatmap_moments(json.dumps(video_data), 15_000, padding_ms=2_000, limit=1)
    assert [(item.start_ms, item.end_ms) for item in padded] == [(18_000, 37_000)]
    assert heatmap_moments('{"markers":[{"kind":"chapter"}]}', 45_000) == []


def test_heatmap_video_card_metadata_uses_matching_public_details():
    details = {"videoId": "abcdefghijk", "title": "Podcast episode", "author": "Example channel",
               "lengthSeconds": "3003"}
    page = f'<script>var ytInitialPlayerResponse = {json.dumps({"videoDetails": details})};</script>'
    parsed = video_metadata(page, "abcdefghijk")
    assert parsed.model_dump() == {
        "title": "Podcast episode", "channel": "Example channel", "duration_ms": 3_003_000,
    }
    assert video_metadata(page, "zyxwvutsrqp") is None
    assert video_metadata("<html>Missing metadata</html>", "abcdefghijk") is None


def test_text_and_timed_subtitles_render_translucent_strips(tmp_path):
    options = GenerateInput(
        request_id=uuid4(), clips=[{"name": "Title test", "start_ms": 0, "end_ms": 1_000}],
        title_overlay={"text": "Test title", "position": "center", "background_opacity": 60},
    )
    layer = document_for(options).layers[-1]
    assert layer.kind == "text" and layer.y + layer.h / 2 == .5
    image = tmp_path / "layer.png"
    graphics_file(image, layer, 360, 72, {})
    with Image.open(image) as strip:
        assert strip.getpixel((0, 0)) == (0, 0, 0, 153)

    style = CaptionStyle(transcript_id="test", y=.16, background_opacity=40)
    painter = Painter([Word("Timed", 100, 900)], style, 360, 640)
    frame = painter.paint(painter.state(500))
    assert frame.getpixel((0, round(640 * .16))) == (0, 0, 0, 102)
    assert frame.getpixel((0, 0)) == (0, 0, 0, 0)


@pytest.mark.parametrize("style", ["full", "compact"])
def test_title_overlay_draws_two_colored_crying_emoji_and_a_font_fallback(tmp_path, style):
    layer = Layer(id="title", kind="text", text="Clippo 😭😭 🔥", size=36, background_style=style)
    output = tmp_path / "title.png"
    graphics_file(output, layer, 720, 140, {})

    with Image.open(output) as overlay:
        pixels = overlay.load()
        colored_columns = [x for x in range(overlay.width) if any(
            alpha > 180 and max(red, green, blue) - min(red, green, blue) > 60
            for red, green, blue, alpha in (pixels[x, y] for y in range(overlay.height))
        )]
        assert colored_columns
        assert sum(right - left > 2 for left, right in zip(colored_columns, colored_columns[1:])) == 1
        assert overlay.getbbox()[2] > colored_columns[-1] + 12


def test_medium_title_increases_aileron_text_weight_without_stroking_emoji():
    regular = TitleFont(30)
    medium = TitleFont(30, medium=True)
    text = "bigmoskyyy"
    regular_ink = ImageStat.Stat(regular.line(text, "white").getchannel("A")).sum[0]
    medium_ink = ImageStat.Stat(medium.line(text, "white").getchannel("A")).sum[0]
    assert medium.text.getname() == ("Aileron", "Regular")
    assert regular_ink < medium_ink < regular_ink * 1.25
    assert medium.line("😭😭🔥", "white") == regular.line("😭😭🔥", "white")


@pytest.mark.parametrize("title", ["Clippo", "Clippo😭😭"])
def test_full_width_title_background_fits_the_rendered_text(tmp_path, title):
    options = GenerateInput(
        request_id=uuid4(), clips=[{"name": "Title test", "start_ms": 0, "end_ms": 1000}],
        title_overlay={"text": title, "size": 30, "background_style": "full", "background_opacity": 50},
    )
    layer = document_for(options).layers[-1]
    output = tmp_path / "title.png"
    foreground = tmp_path / "title-text.png"
    graphics_file(output, layer, 720, 140, {})
    graphics_file(foreground, layer.model_copy(update={"background_opacity": 0}), 720, 140, {})
    with Image.open(output) as overlay, Image.open(foreground) as text:
        left, top, right, bottom = overlay.getbbox()
        _, text_top, _, text_bottom = text.getbbox()
        assert (left, right) == (0, 720)
        assert (text_top - top, bottom - text_bottom) == (8, 8)
        assert abs((top + bottom) / 2 - 70) <= 1
        assert overlay.getpixel((0, 70)) == (0, 0, 0, 128)
        assert (238, 238, 238, 255) in text.get_flattened_data()


def test_compact_title_renders_tight_background_and_wraps_long_text(tmp_path):
    options = GenerateInput(
        request_id=uuid4(), clips=[{"name": "Title test", "start_ms": 0, "end_ms": 1000}],
        title_overlay={
            "text": "Risiko orang gak enakan", "position": "center",
            "background_opacity": 60, "background_style": "compact", "size": 36,
        },
    )
    layer = document_for(options).layers[-1]
    image = tmp_path / "compact.png"
    graphics_file(image, layer, 720, 140, {})
    with Image.open(image) as strip:
        left, top, right, bottom = strip.getbbox()
        assert right - left < 440 and bottom - top < 50
        assert abs((left + right) / 2 - 360) < 2
        assert abs((top + bottom) / 2 - 70) < 2
        assert strip.getpixel((left + 1, top + 1)) == (0, 0, 0, 153)

    layer.text = "Saat kita tidak bisa bilang tidak karena ingin semua orang tetap merasa nyaman"
    graphics_file(image, layer, 720, 140, {})
    with Image.open(image) as strip:
        left, top, right, bottom = strip.getbbox()
        assert right - left <= 720 * .85 + 1 and 50 < bottom - top < 100


def test_youtube_preview_uses_the_range_and_stops_at_its_end(settings, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")

    # A cross-origin player fixture exercises the iframe messages without downloading media.
    frame_html = """<script>
      const origin = new URLSearchParams(location.search).get('origin');
      let id;
      function send(event, info) {
        parent.postMessage(JSON.stringify({id, event, info}), origin);
      }
      window.updatePosition = currentTime => send('infoDelivery', {currentTime, playerState: 1});
      window.loads = [];
      window.pauseCount = 0;
      addEventListener('message', ({source, origin: sender, data}) => {
        if (source !== parent || sender !== origin) return;
        const message = JSON.parse(data);
        id = message.id;
        if (message.event === 'listening') {
          send('initialDelivery', {currentTime: 0, playerState: -1});
        } else if (message.func === 'loadVideoById') {
          window.loads.push(message.args[0]);
          window.updatePosition(message.args[0].startSeconds);
        } else if (message.func === 'pauseVideo') {
          window.pauseCount += 1;
        }
      });
    </script>"""

    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client, sync_playwright() as pw:
        auth = headers(client)
        response = client.post("/api/v1/projects/youtube", headers=auth, json={"url": "https://youtu.be/abcdefghijk"})
        response.raise_for_status()
        project = response.json()
        source_id = client.get(f"/api/v1/projects/{project['id']}").json()["source"]["id"]

        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.route("https://i.ytimg.com/**", lambda route: route.abort())
        page.route("https://www.youtube-nocookie.com/embed/**", lambda route: route.fulfill(
            content_type="text/html", body=frame_html,
        ))
        page.route(f"{url}/api/v1/sources/{source_id}/youtube/moments?seconds=45&limit=2", lambda route: route.fulfill(
            json={
                "status": "available",
                "moments": [
                    {"start_ms": 720_250, "end_ms": 765_250, "score": .92},
                    {"start_ms": 800_000, "end_ms": 830_000, "score": .8},
                ],
            },
        ))
        page.goto(f"{url}/projects/{project['id']}")
        max_clips = page.get_by_label("Max clips", exact=True)
        expect(max_clips).to_have_value("1")
        max_clips.fill("2")
        page.get_by_role("button", name="Scan heatmap").click()
        moments = page.get_by_role("list", name="Available moments")
        moments.get_by_role("button", name="Preview", exact=True).first.click()
        section = page.get_by_role("region", name="Segment preview player")
        expect(section.get_by_text("00:00.000 / 00:45.000", exact=True)).to_be_visible()
        section.get_by_role("button", name="Play segment").click()
        frame = page.frame(url=re.compile(r"https://www.youtube-nocookie.com/embed/"))
        assert frame is not None
        assert frame.evaluate("window.loads") == [{"videoId": "abcdefghijk", "startSeconds": 720.25, "endSeconds": 765.25}]
        frame.evaluate("window.updatePosition(765.30)")
        expect(section.get_by_role("button", name="Replay segment")).to_be_visible()
        expect(section.get_by_role("progressbar")).to_have_attribute("value", "45000")
        assert frame.evaluate("window.pauseCount") == 1

        section.get_by_role("button", name="Replay segment").click()
        expect(section.get_by_role("button", name="Pause segment")).to_be_visible()
        assert frame.evaluate("window.loads.length") == 2
        moments.get_by_role("button", name="Preview", exact=True).click()
        expect(section.get_by_text("00:00.000 / 00:30.000", exact=True)).to_be_visible()
        section.get_by_role("button", name="Close").click()
        expect(section).to_have_count(0)
        browser.close()


def test_clipper_queues_styled_youtube_segments_without_local_media(settings, tmp_path, monkeypatch):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")
    if not asr_available():
        pytest.skip("Install the ASR extra to exercise automatic subtitles.")

    # The API checks that a downloader exists. Keep the worker off so nothing is fetched.
    downloader = tmp_path / "yt-dlp"
    downloader.write_text("#!/bin/sh\nexit 1\n")
    downloader.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.route("https://i.ytimg.com/**", lambda route: route.abort())
        page.goto(url)
        page.set_viewport_size({"width": 390, "height": 740})
        expect(page.get_by_role("button", name="Generate clips")).to_be_in_viewport()
        page.set_viewport_size({"width": 1280, "height": 720})
        page.get_by_label("YouTube URL").fill("https://youtu.be/abcdefghijk")
        page.get_by_label("Mode", exact=True).select_option("manual")
        page.get_by_label("Start time").fill("12:00")
        page.get_by_label("End time").fill("12:45")
        page.get_by_role("button", name="Add moment").click()
        expect(page.get_by_role("list", name="Available moments").get_by_role("checkbox")).to_be_checked()
        expect(page.get_by_label("Start time")).to_have_value("12:00")
        expect(page.get_by_label("End time")).to_have_value("12:45")

        expect(page.get_by_label("Title text")).to_be_visible()
        expect(page.get_by_label("Model (Whisper)")).to_be_hidden()
        subtitle_toggle = page.get_by_role("switch", name="Subtitles", exact=True)
        expect(subtitle_toggle).to_be_checked()
        subtitle_toggle.click()
        expect(subtitle_toggle).not_to_be_checked()
        subtitle_toggle.click()
        expect(subtitle_toggle).to_be_checked()
        page.get_by_text("Advanced styling", exact=True).click()
        expect(page.get_by_label("Subtitle source", exact=True)).to_have_value("auto")
        expect(page.get_by_label("Model (Whisper)")).to_have_value("medium")
        expect(page.get_by_label("Whisper language")).to_have_value("")
        page.get_by_label("Whisper language").select_option("id")
        expect(page.get_by_label("Font Subtitle")).to_have_value("builtin-nunito-black")
        page.get_by_label("Model (Whisper)").select_option("tiny")
        expect(page.get_by_label("Stroke width (px)")).to_have_value("5")
        expect(page.get_by_label("Caption style")).to_have_value("single-word-pop")
        subtitle_position = page.get_by_role("group", name="Subtitle position")
        expect(subtitle_position.get_by_role("radio", name="Bottom")).to_be_checked()
        sample = page.get_by_role("img", name="Subtitle style preview").locator(".single-pop-word")
        expect(sample).to_have_count(1)
        expect(sample).to_have_text("baru")
        expect(sample).to_have_text("mulai.")
        page.get_by_label("Font Subtitle").select_option(label="Montserrat Bold")
        page.get_by_label("Stroke width (px)").fill("4")
        subtitle_position.get_by_text("Top", exact=True).click()
        title_position = page.get_by_role("group", name="Title position", exact=True)
        expect(title_position.get_by_role("radio", name="Lower")).to_be_checked()
        expect(page.get_by_role("combobox", name="Title background", exact=True)).to_have_value("full")
        expect(page.get_by_role("slider", name="Title background opacity (50%)")).to_have_value("50")
        expect(page.get_by_role("slider", name="Title font size (30px)")).to_have_value("30")
        page.get_by_label("Title text").fill("Podcast highlight")
        expect(page.get_by_label("Layout preview")).to_have_count(0)
        title_preview = page.get_by_role("img", name="Title style preview", exact=True)
        expect(title_preview).to_be_visible()
        title_sample = title_preview.get_by_text("Podcast highlight😭😭", exact=True)
        expect(title_sample).to_have_css("font-weight", "500")
        expect(title_sample).to_have_css("color", "rgb(238, 238, 238)")
        expect(page.get_by_role("img", name="Subtitle style preview")).to_be_visible()
        expect(page.get_by_role("button", name="YouTube link")).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_label("Video file")).to_have_count(0)

        def submit_invalid_stroke(route):
            payload = route.request.post_data_json
            payload["captions"]["stroke_width"] = 20
            response = route.fetch(post_data=payload)
            assert response.status == 422
            assert response.json()["details"]["fields"] == [{
                "location": ["body", "captions", "stroke_width"],
                "message": "Input should be less than or equal to 12",
            }]
            route.fulfill(response=response)

        page.route("**/youtube/clips", submit_invalid_stroke, times=1)
        page.get_by_role("button", name="Generate clips").click()
        expect(page.get_by_role("alert")).to_contain_text("Stroke width — Input should be less than or equal to 12")

        with page.expect_response(lambda response: response.url.endswith("/youtube/clips")
                                  and response.request.method == "POST") as queued:
            page.get_by_role("button", name="Generate clips").click()
        result = queued.value
        assert result.status == 202
        payload = result.request.post_data_json
        assert [(clip["start_ms"], clip["end_ms"]) for clip in payload["clips"]] == [(720_000, 765_000)]
        assert payload["captions"]["whisper_model"] == "tiny"
        assert payload["captions"]["language"] == "id"
        assert payload["captions"]["font_id"] == "folder-montserrat-bold"
        assert payload["captions"]["effect"] == "single-word-pop"
        assert payload["captions"]["stroke_width"] == 4
        assert payload["captions"]["y"] == .16
        assert payload["title_overlay"]["position"] == "lower"

        projects = client.get("/api/v1/projects").json()
        assert len(projects) == 1
        project = client.get(f"/api/v1/projects/{projects[0]['id']}").json()
        assert project["source"]["proxy_id"] is None
        export, = project["exports"]
        assert export["job"]["state"] == "queued"
        engine = open_engine(settings)
        try:
            with Session(engine) as db:
                saved = db.get(Export, export["id"])
                job = db.get(Job, export["job"]["id"])
                title = saved.document["layers"][1]
                assert title["text"] == "Podcast highlight😭😭"
                assert title["background_style"] == "full"
                assert title["color"] == "#EEEEEE"
                assert title["background_opacity"] == 50
                assert title["y"] + title["h"] / 2 == pytest.approx(.675)
                assert job.config["captions"]["font_id"] == "folder-montserrat-bold"
                assert job.config["captions"]["whisper_model"] == "tiny"
                assert job.config["captions"]["effect"] == "single-word-pop"
        finally:
            engine.dispose()
        outputs = page.get_by_role("region", name="Exports", exact=True)
        cancel_button = outputs.get_by_role("button", name=f"Cancel {export['name']}", exact=True)
        job_path = f"/api/v1/jobs/{export['job']['id']}"
        with page.expect_response(lambda reply: reply.url.endswith(f"{job_path}/cancel")) as cancelled:
            cancel_button.click()
        assert cancelled.value.json()["state"] == "cancelled"
        expect(outputs.get_by_text("Cancelled", exact=True)).to_be_visible()
        expect(cancel_button).to_have_count(0)
        expect(outputs.get_by_role("link", name="Download MP4")).to_have_count(0)
        browser.close()


def test_clipper_cancels_generation_during_local_transcription(settings, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")
    if not asr_available():
        pytest.skip("Install the ASR extra to exercise automatic subtitles.")

    source = tmp_path / "local-with-audio.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=black:s=320x240:r=30", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
           "-t", "3", "-c:v", "libx264", "-c:a", "aac", str(source))
    with packaged_app(tmp_path, get_port(), with_worker=False) as url, httpx.Client(base_url=url) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.goto(url)
        page.get_by_role("button", name="Local MP4").click()
        page.get_by_label("Video file").set_input_files(source)
        with page.expect_response(lambda reply: "/sources/upload?" in reply.url) as imported:
            page.get_by_role("button", name="Import video").click()
        assert imported.value.status == 202
        engine = open_engine(settings)
        try:
            assert work_once(engine, settings)
            expect(page.get_by_role("link", name="Project details")).to_be_visible()
            expect(page.get_by_role("switch", name="Subtitles", exact=True)).to_be_checked()
            page.get_by_label("Start time").fill("0")
            page.get_by_label("End time").fill("2")
            page.get_by_role("button", name="Add moment").click()
            generate = page.get_by_role("button", name="Generate clips", exact=True)
            with page.expect_response(lambda reply: reply.url.endswith("/transcribe")) as transcribing:
                generate.click()
            job_id = transcribing.value.json()["id"]
            assert claim_job(engine).job_id == job_id

            with page.expect_response(lambda reply: reply.url.endswith(f"/jobs/{job_id}/cancel")) as cancelled:
                page.get_by_role("button", name="Cancel generation", exact=True).click()
            assert cancelled.value.json()["state"] == "cancel_requested"
            expect(page.get_by_text("Cancelling automatic subtitles…", exact=True)).to_be_visible()
            with Session(engine) as db, db.begin():
                db.get(Job, job_id).lease_until = 0
            assert not work_once(engine, settings)
            expect(page.get_by_text("Generation cancelled.", exact=True)).to_be_visible()
            expect(generate).to_be_enabled()
            assert client.get("/api/v1/exports").json() == []
        finally:
            engine.dispose()
            browser.close()


def test_browser_selects_a_moment_and_generates_local_export(settings, fixture_video, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")

    with packaged_app(tmp_path, get_port()) as url, httpx.Client(base_url=url) as client, sync_playwright() as playwright:
        auth = headers(client)
        created = client.post("/api/v1/projects/youtube", headers=auth, json={"url": "https://youtu.be/abcdefghijk"})
        assert created.status_code == 201
        project = created.json()
        route = f"/api/v1/projects/{project['id']}"
        source_id = client.get(route).json()["source"]["id"]
        generator = f"/api/v1/sources/{source_id}/youtube/generate"
        invalid_without_file = client.post(generator, headers=auth, json={
            "request_id": str(uuid4()), "clips": [{"name": "First", "start_ms": 500, "end_ms": 2900}],
        })
        assert invalid_without_file.status_code == 409

        browser = playwright.chromium.launch(executable_path=chrome)
        page = browser.new_page(permissions=["clipboard-read", "clipboard-write"])
        page.set_default_timeout(20_000)
        page.route("https://i.ytimg.com/**", lambda intercepted: intercepted.abort())
        moments_url = f"{url}/api/v1/sources/{source_id}/youtube/moments?seconds=45&limit=1"
        page.route(moments_url, lambda intercepted: intercepted.fulfill(
            json={
                "status": "available", "moments": [{"start_ms": 1500, "end_ms": 2900, "score": .92}],
                "video": {"title": "Example podcast", "channel": "Example channel", "duration_ms": 50_000},
            },
        ))
        page.route(moments_url, lambda intercepted: intercepted.fulfill(
            json={"status": "no_markers", "moments": []},
        ), times=1)
        page.goto(f"{url}/projects/{project['id']}")
        expect(page.get_by_label("Transcript file")).to_be_hidden()
        page.get_by_role("button", name="Scan heatmap").click()
        expect(page.get_by_text("No Most Replayed moments", exact=False)).to_be_visible()
        page.get_by_text("Add timestamp", exact=True).click()
        page.get_by_label("Start time").fill("2348")
        page.get_by_label("Start time").blur()
        expect(page.get_by_label("Start time")).to_have_value("23:48")
        page.get_by_label("Start time").fill("1.5")
        page.get_by_label("End time").fill("2.9")
        page.get_by_role("button", name="Add moment", exact=True).click()
        page.get_by_role("button", name="Scan heatmap").click()
        expect(page.get_by_role("heading", name="Example podcast")).to_be_visible()
        expect(page.get_by_role("region", name="Segments").get_by_text("0.92", exact=True)).to_be_visible()
        timestamp_url = "https://www.youtube.com/watch?v=abcdefghijk&t=1s"
        expect(page.get_by_role("link", name="Open moment on YouTube")).to_have_attribute("href", timestamp_url)
        page.get_by_role("button", name="Copy timestamp").click()
        expect(page.get_by_role("status").filter(has_text="YouTube timestamp link copied.")).to_be_visible()
        assert page.evaluate("navigator.clipboard.readText()") == timestamp_url
        expect(page.get_by_role("button", name="Generate clips")).to_be_enabled()
        expect(page.get_by_role("heading", name="Clip settings")).to_have_count(0)
        expect(page.get_by_label("Video file")).to_have_count(0)
        expect(page.get_by_role("region", name="Title & subtitles")).to_be_visible()
        expect(page.get_by_label("Title text")).to_be_visible()
        assert client.get(route).json()["exports"] == []

        attached = attach_reference(client, route, fixture_video[0], auth)
        assert attached.status_code == 202, attached.text
        page.reload()
        expect(page.get_by_text("Source preview and manual trim", exact=True)).to_be_visible(timeout=20_000)
        expect(page.get_by_label("Video file")).to_have_count(0)
        page.get_by_label("Crop", exact=True).select_option("split-right")

        page.get_by_text("Transcript tools", exact=True).click()
        page.get_by_label("Transcript file").set_input_files({
            "name": "dialogue.srt", "mimeType": "text/plain",
            "buffer": b"1\n00:00:00,500 --> 00:00:02,500\nA local subtitle for this sample.",
        })
        page.get_by_role("button", name="Import transcript").click()
        page.get_by_text("Advanced styling", exact=True).click()
        subtitle_source = page.get_by_label("Subtitle source", exact=True)
        subtitle_source.select_option(label="dialogue.srt")
        subtitle_toggle = page.get_by_role("switch", name="Subtitles", exact=True)
        subtitle_toggle.click()
        expect(subtitle_source).to_have_value("off")
        subtitle_toggle.click()
        expect(subtitle_source).to_have_value(client.get(f"/api/v1/sources/{source_id}/transcripts").json()["items"][0]["id"])
        fonts = client.get("/api/v1/library/fonts").json()
        expected_fonts = {
            "Fredoka Bold", "Nunito Black", "Montserrat Bold", "Montserrat ExtraBold",
            "PlusJakartaSans Bold", "PlusJakartaSans ExtraBold", "Roboto Bold", "Roboto Black",
        }
        assert expected_fonts <= {font["name"] for font in fonts}
        page.get_by_label("Caption style").select_option("animotion")
        font_select = page.get_by_label("Font Subtitle")
        expect(font_select).to_have_value("builtin-fredoka-bold")
        assert expected_fonts <= set(font_select.locator("option").all_text_contents())
        with page.expect_response(lambda reply: reply.url.endswith("/api/v1/library/folder-montserrat-bold/content")) as font_response:
            font_select.select_option(label="Montserrat Bold")
        assert font_response.value.ok
        subtitle_preview = page.get_by_role("img", name="Subtitle style preview")
        expect(subtitle_preview).to_be_visible()
        expect(subtitle_preview.locator(".caption-sample")).to_have_css("font-family", "ClippoGeneratorFont")
        page.get_by_role("group", name="Subtitle position").get_by_text("Top", exact=True).click()
        page.get_by_label("Subtitle background opacity", exact=False).fill("40")
        page.get_by_label("Title text").fill("Podcast highlight 😭😭")
        title_position = page.get_by_role("group", name="Title position", exact=True)
        title_position.get_by_text("Center", exact=True).click()
        page.get_by_role("slider", name="Title background opacity (50%)", exact=True).fill("75")
        page.get_by_role("button", name="Use lower strip").click()
        expect(title_position.get_by_role("radio", name="Lower")).to_be_checked()
        page.get_by_role("combobox", name="Title background", exact=True).select_option("compact")
        page.get_by_role("slider", name="Title font size", exact=False).fill("32")
        expect(page.get_by_role("img", name="Title style preview", exact=True)).to_be_visible()
        expect(page.get_by_label("Layout preview").get_by_text("Podcast highlight😭😭", exact=True)).to_be_visible()
        expect(page.get_by_label("Layout preview").get_by_text("contohnya", exact=True)).to_be_visible()
        with page.expect_request(lambda req: req.method == "POST" and req.url.endswith(generator)) as sent:
            page.get_by_role("button", name="Generate clips").click()
        expect(page.get_by_role("link", name="Download MP4")).to_be_visible(timeout=30_000)
        result = client.get(route).json()
        assert len(result["clips"]) == len(result["exports"]) == 1
        assert result["exports"][0]["job"]["state"] == "succeeded"
        clip = result["clips"][0]
        document = client.get(f"/api/v1/clips/{clip['id']}/document").json()["document"]
        assert document["aspect"] == "9:16" and document["layers"][1]["anchor_x"] == 1
        assert document["captions"]["effect"] == "animotion"
        assert document["captions"]["font_id"] == "folder-montserrat-bold"
        assert document["captions"]["active"] == "#FF704D"
        assert document["captions"]["y"] == .16
        assert document["captions"]["background_opacity"] == 40
        title = document["layers"][2]
        assert title["text"] == "Podcast highlight😭😭" and title["background_opacity"] == 50
        assert title["size"] == 32 and title["background_style"] == "compact"
        assert title["y"] + title["h"] / 2 == pytest.approx(.675)

        request = sent.value.post_data_json
        replay = client.post(generator, headers=auth, json=request)
        assert replay.status_code == 202 and replay.json()[0]["id"] == result["exports"][0]["id"]
        changed = client.post(generator, headers=auth, json={**request, "layout": "center"})
        assert changed.status_code == 409
        assert len(client.get(route).json()["clips"]) == 1
        browser.close()

        assert client.post(f"{route}/trash", headers=auth).status_code == 200
        assert client.request("DELETE", route, headers=auth, json={"confirm_name": project["name"]}).status_code == 200


def test_clipper_renders_local_mp4_with_ratio_and_text_settings(settings, fixture_video, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")
    with packaged_app(tmp_path, get_port()) as url, httpx.Client(base_url=url) as client, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.set_default_timeout(20_000)
        page.route("https://i.ytimg.com/**", lambda intercepted: intercepted.abort())
        page.goto(url)
        expect(page.get_by_role("switch", name="Auto framing")).to_be_checked()
        page.get_by_role("button", name="Local MP4").click()
        expect(page.get_by_label("Video file")).to_be_visible()
        expect(page.get_by_label("Stroke width (px)")).to_be_hidden()
        page.get_by_text("Advanced styling", exact=True).click()
        expect(page.get_by_label("Stroke width (px)")).to_be_visible()
        expect(page.get_by_label("Project name")).to_have_count(0)
        page.get_by_label("Ratio", exact=True).select_option("1:1")
        page.get_by_label("Video file").set_input_files(fixture_video[0])
        page.get_by_role("button", name="Import video").click()
        expect(page.get_by_role("link", name="Project details")).to_be_visible()
        expect(page.get_by_text("Transcript tools", exact=True)).to_have_count(0)

        page.get_by_label("Start time").fill("0.5")
        page.get_by_label("End time").fill("2.9")
        page.get_by_role("button", name="Add moment").click()
        page.get_by_role("list", name="Available moments").get_by_role("button", name="Preview", exact=True).click()
        expect(page.get_by_label("Start time")).to_have_value("0.5")
        expect(page.get_by_label("End time")).to_have_value("2.9")
        preview = page.get_by_role("region", name="Segment preview player")
        expect(preview.get_by_text("00:00.000 / 00:02.400", exact=True)).to_be_visible()
        preview.get_by_role("button", name="Play segment").click()
        expect(preview.get_by_role("button", name="Replay segment")).to_be_visible(timeout=6_000)
        player = preview.locator("video")
        assert player.evaluate("video => video.paused && Math.abs(video.currentTime - 2.9) < .04")
        preview.get_by_role("button", name="Close").click()
        follow = page.get_by_role("switch", name="Auto framing")
        expect(follow).to_be_checked()
        page.get_by_label("Tracking mode").select_option(label="Follow person")
        page.get_by_label("Crop", exact=True).select_option("right")
        follow.click()
        expect(follow).not_to_be_checked()
        expect(page.get_by_label("Crop", exact=True)).to_have_value("right")
        follow.click()
        expect(page.get_by_label("Crop", exact=True)).to_have_value("right")
        expect(page.get_by_label("Tracking mode")).to_have_value("person")
        follow.click()
        subtitle = page.get_by_label("Subtitle source", exact=True)
        if fixture_video[1] and asr_available():
            expect(subtitle).to_have_value("auto")
            subtitle.select_option("off")
        else:
            expect(subtitle).to_have_value("off")
        page.get_by_label("Stroke width (px)").fill("4")
        page.get_by_label("Stroke color").fill("#302040")
        page.get_by_role("button", name="Generate clips").click()
        expect(page.get_by_role("link", name="Download MP4")).to_be_visible(timeout=30_000)
        expect(page.get_by_text("Preview clip", exact=True)).to_be_visible()

        projects = client.get("/api/v1/projects").json()
        assert len(projects) == 1 and projects[0]["name"] == fixture_video[0].stem
        exported = client.get(f"/api/v1/projects/{projects[0]['id']}").json()
        assert len(exported["clips"]) == len(exported["exports"]) == 1
        clip = exported["clips"][0]
        document = client.get(f"/api/v1/clips/{clip['id']}/document").json()["document"]
        assert document["aspect"] == "1:1"
        assert document["layers"][0]["anchor_x"] == 1
        assert document["captions"] is None

        page.get_by_role("link", name="Exports", exact=True).click()
        export_preview = page.get_by_text("Preview clip", exact=True)
        expect(export_preview).to_be_visible()
        video = page.locator("video")
        expect(video).to_have_count(0)
        export_preview.click()
        asset_id = exported["exports"][0]["asset_id"]
        expect(video).to_have_attribute("src", f"/api/v1/assets/{asset_id}/content")
        page.wait_for_function("Math.abs(document.querySelector('video').duration - 2.4) < .05")
        export_preview.click()
        expect(video).to_have_count(0)
        browser.close()


def test_subtitle_editor_queues_corrected_words_with_original_timing(settings, fixture_video, tmp_path):
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome or not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app and install Chrome to run the packaged workflow.")

    job = {"id": "youtube-job", "state": "succeeded", "stage": "ready", "error": None}
    export_id = str(uuid4())
    exported = {"id": export_id, "clip_id": "youtube-clip", "name": "YouTube moment", "revision": 1,
                "asset_id": "youtube-asset", "subtitles_editable": True, "job": job}
    cues = [
        {"start_ms": 200, "end_ms": 600, "words": [{"text": "Hi", "start_ms": 200, "end_ms": 600}]},
        {"start_ms": 800, "end_ms": 1400, "words": [{"text": "resiko", "start_ms": 800, "end_ms": 1400}]},
    ]
    editor_url = f"/exports/{export_id}/subtitles"
    subtitle_route = f"**/api/v1{editor_url}"

    def subtitles(route):
        if route.request.method == "GET":
            route.fulfill(json={"revision": 1, "duration_ms": 4000, "cues": cues, "edits": {}, "offset_ms": 0})
        else:
            route.fulfill(status=202, json={**exported, "revision": 2})

    with packaged_app(tmp_path, get_port(), with_worker=False) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        project_id = str(uuid4())
        project = {"id": project_id, "name": "YouTube moment", "created_at": "2026-12-27"}
        source = {"id": "youtube-source", "name": "YouTube", "metadata": None, "proxy_id": None, "job": None,
                  "youtube": {"watch_url": "https://www.youtube.com/watch?v=abcdefghijk"}}
        old_export = {**exported, "id": "old-export", "name": "Older clip", "subtitles_editable": False}
        page.route("**/api/v1/projects/youtube", lambda route: route.fulfill(status=201, json=project))
        page.route(f"**/api/v1/projects/{project_id}", lambda route: route.fulfill(
            json={**project, "source": source, "clips": [], "exports": [exported, old_export]},
        ))
        page.route("**/api/v1/sources/youtube-source/youtube/moments?*", lambda route: route.fulfill(
            json={"status": "no_markers", "moments": []},
        ))
        page.route("**/api/v1/exports", lambda route: route.fulfill(json=[exported]))
        page.route(f"**/api/v1/exports/{export_id}", lambda route: route.fulfill(json=exported))
        page.route("**/api/v1/assets/youtube-asset/content", lambda route: route.fulfill(
            path=fixture_video[0], content_type="video/mp4",
        ))
        page.route(subtitle_route, subtitles)
        page.goto(url)
        page.get_by_label("YouTube URL").fill("https://youtu.be/abcdefghijk")
        page.get_by_role("button", name="Scan heatmap").click()
        edit_link = page.get_by_role("region", name="Exports").get_by_role("link", name="Edit subtitles")
        expect(edit_link).to_have_count(1)
        edit_link.click()
        expect(page).to_have_url(f"{url}{editor_url}")
        page.reload()
        expect(page.get_by_role("button", name="Render again")).to_be_disabled()
        page.get_by_role("button", name="100 ms earlier").click()
        expect(page.get_by_label("Subtitle offset (ms)")).to_have_value("-100")
        expect(page.get_by_role("button", name="Render again")).to_be_enabled()
        page.get_by_label("Word 1").fill("")
        expect(page.get_by_role("button", name=re.compile("All words hidden"))).to_be_visible()
        page.get_by_role("button", name=re.compile("resiko")).click()
        expect(page.get_by_label("Word 1")).to_have_value("resiko")
        page.get_by_label("Word 1").fill("risiko")
        expect(page.get_by_role("button", name=re.compile("risiko"))).to_be_visible()
        with page.expect_request(lambda request: request.method == "POST" and request.url.endswith("/subtitles")) as sent:
            page.get_by_role("button", name="Render again").click()
        assert sent.value.post_data_json == {
            "expected_revision": 1,
            "offset_ms": -100,
            "edits": {
                "0.0": {"text": "Hi", "start_ms": 200, "end_ms": 600, "hidden": True, "joined": False},
                "1.0": {"text": "risiko", "start_ms": 800, "end_ms": 1400, "hidden": False, "joined": False},
            },
        }
        expect(page.get_by_role("heading", name="Exports", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="Edit subtitles")).to_be_visible()
        page.goto(f"{url}/projects/{project_id}")
        expect(page.get_by_role("link", name="Edit subtitles")).to_have_attribute("href", editor_url)
        browser.close()

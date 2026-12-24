"""Verify transcript-first YouTube projects without fetching external media."""

import os
import shutil
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_m1 import ffmpeg, fixture_video, get_port, headers, packaged_app, settings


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
        page.goto(url)
        page.get_by_role("link", name="New project").click()
        page.get_by_label("Video source").select_option("youtube")
        page.get_by_label("YouTube URL").fill("https://youtu.be/abcdefghijk")
        page.get_by_role("button", name="Create project").click()
        expect(page.get_by_role("link", name="Watch source on YouTube")).to_be_visible()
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

            page.get_by_label("Video file").set_input_files(fixture_video[0])
            expect(page.get_by_role("button", name="Attach video")).to_be_disabled()
            page.get_by_role("checkbox").check()
            page.get_by_role("button", name="Attach video").click()
            expect(page.get_by_text("The uploaded video ends before the end", exact=False)).to_be_visible()
            expect(link).to_have_attribute("href", href)

            page.get_by_label("Video file").set_input_files(source)
            page.get_by_role("checkbox").check()
            page.get_by_role("button", name="Attach video").click()
            expect(page.get_by_role("heading", name="Source preview")).to_be_visible()
            assert client.get(project_route).json()["source"]["id"] == source_id
            expect(link).to_have_attribute("href", href)

        page.get_by_role("button", name="Accept as clip").first.click()
        page.get_by_role("link", name="Open editor").last.click()
        expect(page.get_by_role("heading", name="Clip settings")).to_be_visible()
        expect(page.get_by_label("Source start (s)")).to_have_value(str(first["start_ms"] / 1000).removesuffix(".0"))
        expect(page.get_by_label("Source end (s)")).to_have_value(str(first["end_ms"] / 1000).removesuffix(".0"))
        browser.close()

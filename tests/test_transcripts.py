"""Transcript normalization, local persistence, and browser behavior."""

import hashlib
import json
import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from alembic import command
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright

from clippo.db import new_id, open_engine, timestamp
from clippo.storage import Settings
from clippo.transcripts import MAX_SEGMENTS, MAX_TRANSCRIPT_BYTES, MAX_WORDS, TranscriptError, parse_transcript
from clippo.worker import work_once

from test_m1 import ROOT, fixture_video, get_port, headers, packaged_app, settings, upload

SRT = (
    "2\r\n00:00:00,600 --> 00:00:01,200\r\nThis overlaps.\r\n\r\n"
    "1\r\n00:00:00,100 --> 00:00:00,730\r\n<b>Hi</b>\r\npanjang\r\n"
).encode("utf-8-sig")
VTT = b"""WEBVTT

NOTE Caption file test fixture

cue-a
00:00.500 --> 00:02.600 align:start
Halo <00:01.000><c>dunia begitu </c><00:02.000>yes
"""
JSON = {
    "schema_version": 1,
    "segments": [{
        "text": "Hi, dunia!",
        "start_ms": 750, "end_ms": 2200, "words": [
            {"text": "Hi,", "start_ms": 760, "end_ms": 920},
            {"text": "dunia!", "start_ms": 1100, "end_ms": 2000},
        ],
    }],
}


def test_srt_estimates_deterministically_and_preserves_overlap():
    result = parse_transcript(SRT, "srt", 4000)
    assert result == parse_transcript(SRT, "srt", 4000)
    assert result.has_overlaps
    assert result.word_count == result.estimated_word_count == 4
    first, second = result.segments
    assert first.text == "Hi\npanjang"
    assert (first.start_ms, second.start_ms) == (100, 600)
    assert [(word.text, word.start_ms, word.end_ms) for word in first.words] == [
        ("Hi", 100, 240), ("panjang", 240, 730),
    ]


def test_webvtt_distinguishes_supplied_estimated_and_syllable_markers():
    result = parse_transcript(VTT, "vtt", 4000)
    assert result.segments[0].text == "Halo dunia begitu yes"
    assert [(w.text, w.start_ms, w.end_ms, w.quality) for w in result.segments[0].words] == [
        ("Halo", 500, 1000, "provided"), ("dunia", 1000, 1454, "estimated"),
        ("begitu", 1454, 2000, "estimated"), ("yes", 2000, 2600, "provided"),
    ]
    syllable = parse_transcript(b"WEBVTT\n\n00:00.500 --> 00:01.000\npan<00:00.700>jang", "vtt", 4000)
    assert [(word.text, word.quality) for word in syllable.segments[0].words] == [
        ("panjang", "estimated"),
    ]
    single = parse_transcript(b"WEBVTT\n\n00:00.500 --> 00:01.000\n<c.yellow>Hello</c>", "vtt", 4000)
    assert single.estimated_word_count == 1


def test_json_preserves_times_punctuation_and_gaps():
    result = parse_transcript(json.dumps(JSON).encode(), "json", 2200)
    cue = result.segments[0]
    assert cue.text == "Hi, dunia!"
    assert result.estimated_word_count == 0
    assert [(word.start_ms, word.end_ms) for word in cue.words] == [(760, 920), (1100, 2000)]


@pytest.mark.parametrize(("content", "format_", "message"), [
    (b"\xff", "srt", "UTF-8"),
    (b"1\n00:00:00,000 --> 00:00:05,000\nHi", "srt", "source duration"),
    (b"1\n00:00:61,000 --> 00:00:02,000\nHi", "srt", "Invalid timestamp"),
    (b"1\n00:00:00,000 --> 00:00:00,001\nA B", "srt", "too short"),
    (b"1\n00:00:00,000 --> 00:00:01,000\n<i></i>", "srt", "must contain text"),
    (b"WEBVTT\n00:00.500 --> 00:01.000\nHello", "vtt", "WEBVTT header"),
    (b"WEBVTT\n\n00:00.500 --> 00:01.000\nHello <00:01.000>there", "vtt", "increase strictly"),
    (b"WEBVTT\n\nNOTE Nothing to import", "vtt", "no caption cues"),
    (b"{", "json", "Invalid Clippo JSON"),
    (b'{"schema_version":2,"segments":[]}', "json", "schema_version 1"),
    (b'{"schema_version":true,"segments":[]}', "json", "schema_version 1"),
    (b'{"schema_version":1,"segments":[{"start_ms":0,"end_ms":20,"words":'
     b'[{"text":"first","start_ms":0,"end_ms":10},{"text":"second","start_ms":9,"end_ms":19}]}]}',
     "json", "non-overlapping"),
    (b'{"schema_version":1,"segments":[{"start_ms":0,"end_ms":20,"words":'
     b'[{"text":"\\ud800","start_ms":0,"end_ms":10}]}]}', "json", "invalid Unicode"),
])
def test_rejects_invalid_transcript(content, format_, message):
    with pytest.raises(TranscriptError, match=message):
        parse_transcript(content, format_, 4000)


def test_rejects_cue_word_and_byte_limits():
    with pytest.raises(TranscriptError, match="10,000 cues"):
        parse_transcript(b"00:00:00,000 --> 00:00:01,000\nA\n\n" * (MAX_SEGMENTS + 1), "srt", 4000)
    with pytest.raises(TranscriptError, match="50,000 words"):
        parse_transcript(b"00:00:00,000 --> 00:01:00,000\n" + b"a " * (MAX_WORDS + 1), "srt", 60_000)
    with pytest.raises(TranscriptError, match="2 MiB"):
        parse_transcript(b"x" * (MAX_TRANSCRIPT_BYTES + 1), "srt", 4000)


def create_source(client, fixture_video, engine, settings):
    auth = headers(client)
    project = client.post("/api/v1/projects", json={"name": "Transcript review"}, headers=auth)
    assert project.status_code == 201
    receipt = upload(client, project.json()["id"], fixture_video[0].read_bytes(), auth)
    assert receipt.status_code == 202
    assert work_once(engine, settings)
    return project.json()["id"], receipt.json()["source_id"], auth


def import_file(client, source_id, payload, auth, format_="srt", language=""):
    return client.post(
        f"/api/v1/sources/{source_id}/transcripts",
        params={"filename": f"captions.{format_}", "format": format_, "language": language},
        content=payload, headers={**auth, "Content-Type": "application/octet-stream"},
    )


def test_api_handles_concurrent_duplicates_pagination_and_restart(settings, fixture_video, tmp_path):
    engine = open_engine(settings)
    port = get_port()
    try:
        with packaged_app(tmp_path, port, with_worker=False) as url, httpx.Client(base_url=url) as client:
            _, source_id, auth = create_source(client, fixture_video, engine, settings)
            listing = f"/api/v1/sources/{source_id}/transcripts"
            assert import_file(client, source_id, SRT, {}).status_code == 403
            assert import_file(client, source_id, b"\xff", auth).status_code == 422
            assert import_file(client, source_id, b"x" * (MAX_TRANSCRIPT_BYTES + 1), auth).status_code == 413
            assert client.get(listing).json()["items"] == []

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(import_file, client, source_id, SRT, auth, "srt", tag)
                           for tag in ("id-ID", "ID-id")]
                first, retry = sorted((future.result() for future in futures), key=lambda res: -res.status_code)
            assert (first.status_code, retry.status_code) == (201, 200)
            assert first.json() == retry.json()
            assert first.json()["has_overlaps"]
            assert first.json()["language"] == "id-id"

            vtt = import_file(client, source_id, VTT, auth, "vtt")
            encoded = json.dumps(JSON).encode()
            supplied = import_file(client, source_id, encoded, auth, "json")
            assert vtt.status_code == supplied.status_code == 201
            assert [vtt.json()["timing_quality"], supplied.json()["timing_quality"]] == ["mixed", "provided"]
            vtt_id = vtt.json()["id"]
            assert client.get(listing, params={"limit": 1}).json()["items"] == [supplied.json()]
            assert client.get(listing, params={"offset": 1, "limit": 1}).json()["items"] == [vtt.json()]
            first_segments = f"/api/v1/transcripts/{first.json()['id']}/segments"
            first_page = client.get(first_segments, params={"limit": 1}).json()
            assert first_page["items"][0]["ordinal"] == 0 and first_page["next_offset"] == 1
            assert client.get(first_segments, params={"offset": 1}).json()["next_offset"] is None
            words = f"/api/v1/transcripts/{vtt_id}/segments/0/words"
            page = client.get(words, params={"limit": 1}).json()
            assert page["items"][0]["quality"] == "provided" and page["next_offset"] == 1
            assert client.get(words, params={"offset": 1}).json()["items"][0]["start_ms"] == 1000
            assert client.get(words.replace("/0/", "/1/")).status_code == 404

        with packaged_app(tmp_path, port, with_worker=False) as url, httpx.Client(base_url=url) as client:
            assert [item["version"] for item in client.get(listing).json()["items"]] == [3, 2, 1]
    finally:
        engine.dispose()


def test_migration_keeps_existing_manual_clip(tmp_path, monkeypatch, fixture_video):
    settings = Settings(tmp_path / "old-storage", ROOT / "apps/web/build")
    monkeypatch.setenv("CLIPPO_STORAGE", str(settings.root))
    config = Config(ROOT / "apps/backend/alembic.ini")
    command.upgrade(config, "0001")
    engine = open_engine(settings)
    port = get_port()
    try:
        # Seed revision 0001 using its original columns. Running the latest API
        # against that pre-migration schema would bypass its startup contract.
        project_id, source_id, proxy_id, job_id, clip_id = (new_id() for _ in range(5))
        source, with_audio = fixture_video
        data = source.read_bytes()
        settings.media_path("sources", source_id, ".upload").write_bytes(data)
        settings.media_path("proxies", proxy_id).write_bytes(data)
        facts = {"duration_ms": 4000, "width": 640, "height": 360, "fps": 25, "has_audio": with_audio}
        clip = {"id": clip_id, "name": "From M1", "start_ms": 100, "end_ms": 1800, "revision": 1}
        now = timestamp()
        with sqlite3.connect(settings.root / "clippo.db") as db:
            db.execute("INSERT INTO projects (id,name,created_at) VALUES (?,?,?)", (project_id, "Existing M1", now))
            db.executemany("INSERT INTO assets (id,kind,bytes,sha256) VALUES (?,?,?,?)", [
                (source_id, "sources", len(data), hashlib.sha256(data).hexdigest()),
                (proxy_id, "proxies", len(data), None),
            ])
            db.execute("""INSERT INTO sources (id,project_id,name,created_at,original_id,proxy_id,metadata_json)
                          VALUES (?,?,?,?,?,?,?)""",
                       (source_id, project_id, source.name, now, source_id, proxy_id, json.dumps(facts)))
            db.execute("""INSERT INTO jobs (id,source_id,kind,state,stage,attempts,created_at)
                          VALUES (?,?,'import','succeeded','ready',1,?)""", (job_id, source_id, now))
            db.execute("""INSERT INTO clips (id,source_id,name,start_ms,end_ms,revision,created_at)
                          VALUES (?,?,?,?,?,?,?)""",
                       (clip_id, source_id, clip["name"], clip["start_ms"], clip["end_ms"], 1, now))

        command.upgrade(config, "head")
        command.check(config)
        with packaged_app(tmp_path, port, with_worker=False) as url, httpx.Client(base_url=url) as client:
            assert client.get(f"/api/v1/projects/{project_id}").json()["clips"] == [clip]
            assert import_file(client, source_id, SRT, headers(client)).status_code == 201
            queued = client.post("/api/v1/exports", headers=headers(client),
                                 json={"clip_id": clip["id"], "expected_revision": clip["revision"]})
            assert queued.status_code == 202
            assert work_once(engine, settings)
            result = client.get(f"/api/v1/exports/{queued.json()['id']}").json()
            assert result["job"]["state"] == "succeeded"
            assert client.get(f"/api/v1/assets/{result['asset_id']}/content").status_code == 200
    finally:
        engine.dispose()


def test_browser_import_select_seek_and_reopen(settings, fixture_video, tmp_path):
    if not (settings.web_root / "200.html").is_file():
        pytest.skip("Build the web app first.")
    chrome = os.getenv("CLIPPO_TEST_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("Install Chrome or Chromium first.")
    engine = open_engine(settings)
    port = get_port()
    try:
        with packaged_app(tmp_path, port, with_worker=False) as url, httpx.Client(base_url=url) as client:
            project_id, _, _ = create_source(client, fixture_video, engine, settings)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=chrome)
                page = browser.new_page()
                page.goto(f"{url}/projects/{project_id}")
                expect(page.get_by_role("heading", name="Source preview")).to_be_visible()
                page.wait_for_function("() => document.querySelector('video')?.readyState >= 1")

                file = page.get_by_label("Transcript file")
                submit = page.get_by_role("button", name="Import transcript")
                file.set_input_files({"name": "mixed.vtt", "mimeType": "text/vtt", "buffer": VTT})
                submit.click()
                expect(page.get_by_text("Mixed timing", exact=True)).to_be_visible()
                page.get_by_role("button", name="Show words").click()
                expect(page.get_by_text("Estimated", exact=True)).to_have_count(2)
                expect(page.get_by_text("Supplied", exact=True)).to_have_count(2)
                page.get_by_role("button", name="00:00.500 Halo dunia begitu yes").click()
                expect(page.get_by_label("Playhead")).to_have_value("500")
                assert abs(page.locator("video").evaluate("video => video.currentTime") - 0.5) < 0.03

                literal = b"1\n00:00:00,600 --> 00:00:01,500\n<img src=x onerror=alert(1)> literal"
                file.set_input_files({"name": "literal.srt", "mimeType": "text/plain", "buffer": literal})
                submit.click()
                expect(page.get_by_text("<img src=x onerror=alert(1)> literal", exact=True)).to_be_visible()
                expect(page.locator(".cue-text img")).to_have_count(0)

                versions = page.get_by_label("Transcript version")
                versions.select_option(label="v1 · mixed.vtt")
                expect(page.get_by_text("Mixed timing", exact=True)).to_be_visible()
                file.set_input_files({"name": "invalid.json", "mimeType": "application/json", "buffer": b"{"})
                submit.click()
                expect(page.get_by_role("alert")).to_contain_text("Invalid Clippo JSON")
                expect(page.get_by_text("Mixed timing", exact=True)).to_be_visible()

                page.reload()
                expect(versions).to_have_value(versions.get_by_role("option", name="v2 · literal.srt").get_attribute("value"))
                expect(versions.get_by_role("option", name="v1 · mixed.vtt")).to_be_attached()
                browser.close()
    finally:
        engine.dispose()

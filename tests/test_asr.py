"""Tests for Faster-Whisper model selection, auto-detect, and job config migration."""

import io
import json
import sys
import types
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from clippo import asr_engine, providers
from clippo.api import create_app
from clippo.db import Asset, Job, Project, Source, Transcript, open_engine
from clippo.storage import Settings
from clippo.worker import claim_job, require_lease, update_lease

ROOT = Path(__file__).resolve().parents[1]


def _make_ready_source(engine, settings: Settings, has_audio: bool = True) -> str:
    with Session(engine) as db, db.begin():
        project = Project(name="ASR test")
        db.add(project)
        db.flush()
        original = Asset(kind="sources", bytes=12, sha256="a" * 64)
        proxy = Asset(kind="proxies", bytes=12, sha256="b" * 64)
        db.add_all([original, proxy])
        db.flush()
        source = Source(
            project_id=project.id,
            name="sample.mp4",
            original_id=original.id,
            proxy_id=proxy.id,
            metadata_json={"duration_ms": 5000, "width": 640, "height": 360, "fps": 30.0, "has_audio": has_audio},
        )
        db.add(source)
        db.flush()
        return source.id


def _make_local_model(tmp_path: Path, name: str = "custom-local") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    for filename in ("model.bin", "tokenizer.json", "config.json"):
        (folder / filename).write_bytes(b"stub")
    return folder


def _setup_client(tmp_path: Path, monkeypatch):
    settings = Settings(tmp_path / "storage", ROOT / "apps/web/build")
    monkeypatch.setenv("CLIPPO_STORAGE", str(settings.root))
    config = Config(ROOT / "apps/backend/alembic.ini")
    command.upgrade(config, "head")
    app = create_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    token = client.get("/api/v1/session").json()["nonce"]
    headers = {"Origin": "http://127.0.0.1:8765", "X-Clippo-Nonce": token}
    return settings, open_engine(settings), client, headers


def test_asr_status_reports_allowlisted_models_and_availability(tmp_path, monkeypatch):
    _, _, client, _ = _setup_client(tmp_path, monkeypatch)
    monkeypatch.delenv("CLIPPO_ASR_MODEL", raising=False)

    monkeypatch.setattr(providers, "faster_whisper_available", lambda: False)
    unavailable = client.get("/api/v1/providers/asr").json()
    assert unavailable == {
        "available": False,
        "model": None,
        "models": ["tiny", "base", "small", "medium", "large-v3"],
        "default_model": "small",
        "local_model": None,
    }

    monkeypatch.setattr(providers, "faster_whisper_available", lambda: True)
    available = client.get("/api/v1/providers/asr").json()
    assert available["available"] is True
    assert available["model"] == "small"
    assert available["default_model"] == "small"
    assert available["local_model"] is None

    local = _make_local_model(tmp_path, "whisper-local")
    monkeypatch.setenv("CLIPPO_ASR_MODEL", str(local))
    with_local = client.get("/api/v1/providers/asr").json()
    assert with_local["local_model"] == "whisper-local"
    assert with_local["default_model"] == "whisper-local"
    assert with_local["models"][0] == "whisper-local"


def test_transcribe_validates_model_and_deduplicates_per_model(tmp_path, monkeypatch):
    settings, engine, client, headers = _setup_client(tmp_path, monkeypatch)
    monkeypatch.delenv("CLIPPO_ASR_MODEL", raising=False)
    monkeypatch.setattr(providers, "faster_whisper_available", lambda: True)
    source_id = _make_ready_source(engine, settings)

    bad = client.post(f"/api/v1/sources/{source_id}/transcribe", json={"model": "../escape"}, headers=headers)
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_model"

    default_job = client.post(f"/api/v1/sources/{source_id}/transcribe", json={}, headers=headers)
    assert default_job.status_code == 202
    same_job = client.post(f"/api/v1/sources/{source_id}/transcribe", json={"model": "small"}, headers=headers)
    assert same_job.status_code == 202
    assert same_job.json()["id"] == default_job.json()["id"]

    tiny_job = client.post(f"/api/v1/sources/{source_id}/transcribe", json={"model": "tiny"}, headers=headers)
    assert tiny_job.status_code == 202
    assert tiny_job.json()["id"] != default_job.json()["id"]

    with Session(engine) as db:
        assert db.get(Job, default_job.json()["id"]).config == {"model": "small"}
        assert db.get(Job, tiny_job.json()["id"]).config == {"model": "tiny"}


def test_process_transcription_uses_selected_model_and_local_override(tmp_path, monkeypatch):
    settings, engine, client, headers = _setup_client(tmp_path, monkeypatch)
    monkeypatch.delenv("CLIPPO_ASR_MODEL", raising=False)
    monkeypatch.setattr(providers, "faster_whisper_available", lambda: True)
    source_id = _make_ready_source(engine, settings)
    calls = []

    def fake_run_media(args, heartbeat, timeout):
        calls.append((args, timeout))
        return json.dumps({
            "schema_version": 1,
            "segments": [{
                "start_ms": 100,
                "end_ms": 900,
                "words": [{"text": "halo", "start_ms": 100, "end_ms": 900}],
            }],
        }).encode()

    monkeypatch.setattr(providers, "run_media", fake_run_media)

    client.post(f"/api/v1/sources/{source_id}/transcribe", json={"model": "tiny"}, headers=headers)
    claim = claim_job(engine)
    providers.process_transcription(engine, settings, claim, update_lease, require_lease)
    assert calls[0][0][-2] == "tiny"
    assert calls[0][1] >= 900

    local = _make_local_model(tmp_path, "local-tiny")
    monkeypatch.setenv("CLIPPO_ASR_MODEL", str(local))
    client.post(f"/api/v1/sources/{source_id}/transcribe", json={"model": "local-tiny"}, headers=headers)
    claim_local = claim_job(engine)
    providers.process_transcription(engine, settings, claim_local, update_lease, require_lease)
    assert calls[1][0][-2] == str(local.resolve())
    assert calls[1][1] >= 300

    with Session(engine) as db:
        names = [row.name for row in db.query(Transcript).order_by(Transcript.version).all()]
    assert names == ["Whisper (tiny)", "Offline transcription"]


def test_asr_engine_auto_detect_and_clean_stdout(tmp_path, monkeypatch):
    recorded = {}

    class FakeWord:
        def __init__(self, word, start, end):
            self.word = word
            self.start = start
            self.end = end

    class FakeSegment:
        def __init__(self):
            self.words = [FakeWord(" halo", 0.1, 0.6)]

    class FakeWhisperModel:
        def __init__(self, model, device, compute_type, local_files_only):
            print("download progress noise")
            recorded["init"] = (model, device, compute_type, local_files_only)

        def transcribe(self, samples, **kwargs):
            print("transcribe noise")
            recorded["transcribe_kwargs"] = kwargs
            return [FakeSegment()], types.SimpleNamespace(language="id")

    class FakeWave:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def getnframes(self):
            return 16

        def readframes(self, _):
            return b"\x00\x00" * 16

    fake_fw = types.SimpleNamespace(WhisperModel=FakeWhisperModel)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_engine.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(asr_engine.wave, "open", lambda *args, **kwargs: FakeWave())
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)

    buffer = io.BytesIO()
    fake_stdout = types.SimpleNamespace(buffer=buffer, write=lambda s: None, flush=lambda: None)
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr(sys, "argv", ["clippo.asr_engine", "input.mp4", "small", "1000"])
    asr_engine.main()

    assert recorded["init"] == ("small", "cpu", "int8", False)
    assert "language" not in recorded["transcribe_kwargs"]
    assert recorded["transcribe_kwargs"]["word_timestamps"] is True
    assert recorded["transcribe_kwargs"]["vad_filter"] is True
    parsed = json.loads(buffer.getvalue().decode())
    assert parsed["segments"][0]["words"][0]["text"] == "halo"

    local = _make_local_model(tmp_path, "offline-model")
    buffer_local = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=buffer_local, write=lambda s: None, flush=lambda: None))
    monkeypatch.setattr(sys, "argv", ["clippo.asr_engine", "input.mp4", str(local), "1000"])
    asr_engine.main()
    assert recorded["init"] == (str(local), "cpu", "int8", True)
    assert asr_engine.os.environ["HF_HUB_OFFLINE"] == "1"
    assert asr_engine.os.environ["TRANSFORMERS_OFFLINE"] == "1"


def test_migration_0011_to_0012_roundtrip(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setenv("CLIPPO_STORAGE", str(storage))
    config = Config(ROOT / "apps/backend/alembic.ini")
    command.upgrade(config, "0011")

    engine = open_engine(Settings(storage, ROOT / "apps/web/build"))
    with engine.begin() as db:
        db.execute(text("INSERT INTO projects (id, name, created_at) VALUES ('p1', 'P', '2026-01-01T00:00:00Z')"))
        db.execute(text("INSERT INTO sources (id, project_id, name, created_at) VALUES ('s1', 'p1', 'v.mp4', '2026-01-01T00:00:00Z')"))
        db.execute(text(
            "INSERT INTO jobs (id, source_id, kind, state, stage, attempts, created_at) "
            "VALUES ('j1', 's1', 'transcribe', 'queued', 'queued', 0, '2026-01-01T00:00:00Z')"
        ))

    command.upgrade(config, "head")
    with engine.begin() as db:
        value = db.execute(text("SELECT config FROM jobs WHERE id = 'j1'")).scalar_one()
    assert value is None

    command.downgrade(config, "0011")
    command.upgrade(config, "head")
    with engine.begin() as db:
        value = db.execute(text("SELECT config FROM jobs WHERE id = 'j1'")).scalar_one()
    assert value is None

"""Tests for the optional per-app local export folder and auto-save behavior."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from clippo.api import create_app
from clippo.db import Asset, Clip, Export, Job, Project, Source, open_engine
from clippo.export_dir import auto_save_export, copy_export_to_folder
from clippo.storage import Settings

ROOT = Path(__file__).resolve().parents[1]


def _setup(tmp_path: Path, monkeypatch):
    settings = Settings(tmp_path / "storage", ROOT / "apps/web/build")
    monkeypatch.setenv("CLIPPO_STORAGE", str(settings.root))
    config = Config(ROOT / "apps/backend/alembic.ini")
    command.upgrade(config, "head")
    app = create_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    token = client.get("/api/v1/session").json()["nonce"]
    auth = {"Origin": "http://127.0.0.1:8765", "X-Clippo-Nonce": token}
    return settings, open_engine(settings), client, auth


def test_export_folder_settings_and_validation(tmp_path, monkeypatch):
    _, _, client, auth = _setup(tmp_path, monkeypatch)
    initial = client.get("/api/v1/settings/export-folder").json()
    assert initial == {"export_dir": None, "auto_save": True}

    relative = client.put("/api/v1/settings/export-folder", headers=auth, json={"export_dir": "relative/path", "auto_save": True})
    assert relative.status_code == 422

    dest = tmp_path / "my-clips"
    saved = client.put("/api/v1/settings/export-folder", headers=auth, json={"export_dir": str(dest), "auto_save": True})
    assert saved.status_code == 200
    assert saved.json() == {"export_dir": str(dest.resolve()), "auto_save": True}
    assert dest.is_dir()

    cleared = client.put("/api/v1/settings/export-folder", headers=auth, json={"export_dir": None, "auto_save": False})
    assert cleared.status_code == 200
    assert cleared.json() == {"export_dir": None, "auto_save": False}


def test_copy_and_save_export_never_overwrites(tmp_path, monkeypatch):
    settings, engine, client, auth = _setup(tmp_path, monkeypatch)
    dest = tmp_path / "saved"
    src = settings.media_path("exports", "11111111-1111-1111-1111-111111111111")
    src.write_bytes(b"mp4-one")

    first = copy_export_to_folder(src, dest, "Podcast: clip!")
    second = copy_export_to_folder(src, dest, "Podcast: clip!")
    assert first.name == "Podcast clip.mp4"
    assert second.name == "Podcast clip (2).mp4"
    assert first.read_bytes() == b"mp4-one"
    assert second.read_bytes() == b"mp4-one"

    client.put("/api/v1/settings/export-folder", headers=auth, json={"export_dir": str(dest), "auto_save": True})
    auto_file = auto_save_export(settings.root, src, "Auto Clip")
    assert auto_file is not None and auto_file.name == "Auto Clip.mp4"

    with Session(engine) as db, db.begin():
        project = Project(name="P")
        db.add(project)
        db.flush()
        source = Source(project_id=project.id, name="s")
        db.add(source)
        db.flush()
        clip = Clip(source_id=source.id, name="Manual 1", start_ms=0, end_ms=1000)
        db.add(clip)
        db.flush()
        job = Job(source_id=source.id, kind="youtube_clip", state="succeeded", stage="ready")
        db.add(job)
        db.flush()
        asset = Asset(id="11111111-1111-1111-1111-111111111111", kind="exports", bytes=7)
        db.add(asset)
        db.flush()
        item = Export(clip_id=clip.id, job_id=job.id, asset_id=asset.id, name="Manual 1", revision=1, start_ms=0, end_ms=1000)
        db.add(item)
        db.flush()
        export_id = item.id

    res = client.post(f"/api/v1/exports/{export_id}/save", headers=auth)
    assert res.status_code == 200
    assert Path(res.json()["saved_path"]).read_bytes() == b"mp4-one"

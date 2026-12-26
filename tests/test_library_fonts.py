"""Tests for auto-discovering fonts dropped into apps/backend/clippo/fonts/."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from clippo import library_fonts
from clippo.api import create_app
from clippo.storage import Settings

ROOT = Path(__file__).resolve().parents[1]


def test_folder_fonts_discovered_served_and_validated(tmp_path, monkeypatch):
    font_dir = tmp_path / "fonts"
    font_dir.mkdir()
    sample_ttf = library_fonts.FONT_DIR / "Fredoka-Bold.ttf"
    dropped = font_dir / "My_Custom-Font.ttf"
    dropped.write_bytes(sample_ttf.read_bytes())

    # Invalid magic header and symlink must be skipped safely.
    (font_dir / "Broken.ttf").write_bytes(b"not-a-font")
    outside = tmp_path / "outside.ttf"
    outside.write_bytes(sample_ttf.read_bytes())
    (font_dir / "Linked.ttf").symlink_to(outside)

    monkeypatch.setattr(library_fonts, "FONT_DIR", font_dir)

    settings = Settings(tmp_path / "storage", ROOT / "apps/web/build")
    monkeypatch.setenv("CLIPPO_STORAGE", str(settings.root))
    command.upgrade(Config(ROOT / "apps/backend/alembic.ini"), "head")
    client = TestClient(create_app(settings), base_url="http://127.0.0.1:8765")

    items = client.get("/api/v1/library/fonts").json()
    folder_items = [item for item in items if item["id"].startswith("folder-")]
    assert folder_items == [{"id": "folder-my-custom-font", "name": "My Custom Font", "kind": "fonts"}]

    content = client.get("/api/v1/library/folder-my-custom-font/content")
    assert content.status_code == 200
    assert content.content == sample_ttf.read_bytes()

    assert client.get("/api/v1/library/folder-broken/content").status_code == 404
    assert client.get("/api/v1/library/folder-linked/content").status_code == 404

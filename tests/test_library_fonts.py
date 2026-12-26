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


def test_modern_subtitle_fonts_load_with_pillow():
    from PIL import ImageFont

    items = library_fonts.local_fonts()
    names = {spec[0] for spec in items.values()}
    for expected in (
        "Montserrat Bold",
        "Montserrat ExtraBold",
        "PlusJakartaSans Bold",
        "PlusJakartaSans ExtraBold",
        "Roboto Bold",
        "Roboto Black",
    ):
        assert expected in names
    for _, path, _, _ in items.values():
        font = ImageFont.truetype(str(path), 32)
        assert font.getbbox("Clippo 123") is not None


def test_typewriter_effect_reveals_letters_progressively():
    from clippo.captions import CaptionStyle, Painter, Word

    words = [Word("Halo", 0, 400), Word("Dunia", 400, 1000)]
    style = CaptionStyle(transcript_id="segment", effect="typewriter", size=48)
    painter = Painter(words, style, 720, 1280)

    start_state = painter.state(10)
    mid_state = painter.state(250)
    end_state = painter.state(390)
    assert start_state[0] == 0 and start_state[1] == 0
    assert 1 <= start_state[2] < mid_state[2] <= end_state[2] == len("Halo")

    # Painted frames must grow in visible opaque pixel count as more letters appear.
    def opaque_pixels(state):
        image = painter.paint(state)
        return sum(1 for a in image.getchannel("A").getdata() if a > 0)

    assert opaque_pixels(start_state) < opaque_pixels(end_state)
    next_word = painter.state(450)
    assert next_word[1] == 1 and next_word[2] >= 1

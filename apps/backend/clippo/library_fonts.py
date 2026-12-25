"""Resolve font assets shipped with Clippo alongside uploaded library fonts."""

from pathlib import Path

from .db import LibraryAsset

FONT_DIR = Path(__file__).with_name("fonts")
BUILTIN_FONTS = {
    "builtin-fredoka-bold": (
        "Fredoka Bold", "Fredoka-Bold.ttf", 48_588,
        "a7d1d662d6afe2bc7f9ba11dc6247eb06d9587c2210fee04d9edb83d555670c2",
    ),
    "builtin-nunito-black": (
        "Nunito Black", "Nunito-Black.ttf", 125_376,
        "9caa6d5464d4438c3092a05d47952099e208862cacd5f655acb64012a1a15e78",
    ),
}


def get_font(db, id):
    if id in BUILTIN_FONTS:
        name, _, size, sha256 = BUILTIN_FONTS[id]
        return LibraryAsset(id=id, kind="fonts", name=name, suffix=".ttf", bytes=size, sha256=sha256)
    font = db.get(LibraryAsset, id)
    return font if font is not None and font.kind == "fonts" else None


def library_path(settings, asset):
    if asset.kind == "fonts" and asset.id in BUILTIN_FONTS:
        return FONT_DIR / BUILTIN_FONTS[asset.id][1]
    return settings.media_path(asset.kind, asset.id, asset.suffix)

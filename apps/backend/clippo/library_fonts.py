"""Resolve font assets shipped with or dropped into Clippo alongside uploaded library fonts."""

import hashlib
import re
from pathlib import Path

from .db import LibraryAsset

FONT_DIR = Path(__file__).with_name("fonts")
PUBLIC_SANS_MEDIUM = "PublicSans-Medium.ttf"
MAX_LOCAL_FONT_BYTES = 8 * 1024 * 1024
BUILTIN_FONTS = {
    "builtin-fredoka-bold": (
        "Fredoka Bold", "Fredoka-Bold.ttf", 48_588,
        "a7d1d662d6afe2bc7f9ba11dc6247eb06d9587c2210fee04d9edb83d555670c2",
    ),
    "builtin-nunito-black": (
        "Nunito Black", "Nunito-Black.ttf", 125_376,
        "9caa6d5464d4438c3092a05d47952099e208862cacd5f655acb64012a1a15e78",
    ),
    "builtin-public-sans-regular": (
        "Public Sans Regular", "PublicSans-Regular.ttf", 84_836,
        "b577e9bc9887284e90aae5ad0699689ce36b5cd96207efbec68f77f8aed88379",
    ),
    "builtin-public-sans-medium": (
        "Public Sans Medium", PUBLIC_SANS_MEDIUM, 84_576,
        "ca804b5c7569a59f1507c5d3e1aa389c354bf2ae6b864bc537fa7672d28469d6",
    ),
}
_BUILTIN_FILES = {spec[1] for spec in BUILTIN_FONTS.values()}


def _folder_font_id(stem: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:80]
    return f"folder-{slug or 'font'}"


def _folder_font_name(stem: str) -> str:
    cleaned = re.sub(r"[_-]+", " ", stem).strip()
    return cleaned[:120] or "Custom font"


def local_fonts() -> dict[str, tuple[str, Path, int, str]]:
    """Scan FONT_DIR for extra user-dropped .ttf/.otf font files."""
    if not FONT_DIR.is_dir():
        return {}
    found: dict[str, tuple[str, Path, int, str]] = {}
    for candidate in sorted(FONT_DIR.iterdir(), key=lambda p: p.name.lower()):
        if candidate.name in _BUILTIN_FILES or candidate.is_symlink() or not candidate.is_file():
            continue
        suffix = candidate.suffix.lower()
        if suffix not in (".ttf", ".otf"):
            continue
        size = candidate.stat().st_size
        if size < 4 or size > MAX_LOCAL_FONT_BYTES:
            continue
        data = candidate.read_bytes()
        if data[:4] not in (b"OTTO", b"\x00\x01\x00\x00"):
            continue
        font_id = _folder_font_id(candidate.stem)
        if font_id in found:
            short_hash = hashlib.sha256(candidate.name.encode()).hexdigest()[:6]
            font_id = f"{font_id}-{short_hash}"
        digest = hashlib.sha256(data).hexdigest()
        found[font_id] = (_folder_font_name(candidate.stem), candidate, size, digest)
    return found


def get_font(db, id):
    if id in BUILTIN_FONTS:
        name, _, size, sha256 = BUILTIN_FONTS[id]
        return LibraryAsset(id=id, kind="fonts", name=name, suffix=".ttf", bytes=size, sha256=sha256)
    dropped = local_fonts().get(id)
    if dropped is not None:
        name, path, size, sha256 = dropped
        return LibraryAsset(id=id, kind="fonts", name=name, suffix=path.suffix.lower(), bytes=size, sha256=sha256)
    font = db.get(LibraryAsset, id)
    return font if font is not None and font.kind == "fonts" else None


def library_path(settings, asset):
    if asset.kind == "fonts" and asset.id in BUILTIN_FONTS:
        return FONT_DIR / BUILTIN_FONTS[asset.id][1]
    if asset.kind == "fonts" and asset.id.startswith("folder-"):
        dropped = local_fonts().get(asset.id)
        if dropped is not None:
            return dropped[1]
    return settings.media_path(asset.kind, asset.id, asset.suffix)

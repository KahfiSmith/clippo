"""Bounded portable template archives with managed image and font assets."""

import hashlib
import json
import re
import stat
from io import BytesIO
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from PIL import Image, ImageFont

from .db import LibraryAsset, new_id

BUNDLE_LIMIT = 32 * 1024 * 1024
ENTRY_LIMIT = 16
ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def pack(template, assets, settings):
    if len(assets) + 1 > ENTRY_LIMIT or sum(asset.bytes for asset in assets.values()) > BUNDLE_LIMIT - 131_072:
        raise ValueError("Template assets exceed the portable bundle limit.")
    stream = BytesIO()
    manifest = {"name": template.name, "layout": template.layout.model_dump(), "assets": {}}
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for id, asset in assets.items():
            path = settings.media_path(asset.kind, id, asset.suffix)
            if not path.is_file() or path.stat().st_size != asset.bytes:
                raise ValueError("A template asset is missing or has changed.")
            payload = path.read_bytes()
            if hashlib.sha256(payload).hexdigest() != asset.sha256:
                raise ValueError("A template asset has changed.")
            manifest["assets"][id] = {"kind": asset.kind, "suffix": asset.suffix, "name": asset.name}
            archive.writestr(f"assets/{id}", payload)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    return stream.getvalue()


def read_bundle(data):
    if len(data) > BUNDLE_LIMIT:
        raise ValueError("Choose a template bundle up to 32 MiB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if (not 1 <= len(entries) <= ENTRY_LIMIT or len(names) != len(entries)
                    or sum(entry.file_size for entry in entries) > BUNDLE_LIMIT
                    or any(entry.flag_bits & 1 or stat.S_ISLNK(entry.external_attr >> 16)
                           or (entry.filename != "manifest.json"
                               and not ID.fullmatch(entry.filename.removeprefix("assets/")))
                           or (entry.filename != "manifest.json" and not entry.filename.startswith("assets/"))
                           for entry in entries)):
                raise ValueError("The template archive contains unsupported entries.")
            with archive.open("manifest.json") as stream:
                manifest_bytes = stream.read(131_073)
            if len(manifest_bytes) > 131_072:
                raise ValueError("The template manifest is too large.")
            manifest = json.loads(manifest_bytes)
            assets = manifest.pop("assets", {})
            if names != {"manifest.json", *(f"assets/{id}" for id in assets)}:
                raise ValueError("The template archive and manifest do not match.")
            files = {}
            remaining = BUNDLE_LIMIT - len(manifest_bytes)
            for id, spec in assets.items():
                with archive.open(f"assets/{id}") as stream:
                    payload = stream.read(remaining + 1)
                remaining -= len(payload)
                if remaining < 0:
                    raise ValueError("The template archive exceeds its size limit.")
                kind, suffix, name = spec["kind"], spec["suffix"], spec["name"]
                if kind == "images" and suffix == ".png":
                    with Image.open(BytesIO(payload), formats=("PNG",)) as image:
                        if max(image.size) > 4096 or image.width * image.height > 8_000_000:
                            raise ValueError("A bundle image exceeds the pixel limit.")
                        image.verify()
                elif kind == "fonts" and suffix in (".ttf", ".otf"):
                    if len(payload) > 8 * 1024 ** 2 or payload[:4] not in (b"OTTO", b"\0\1\0\0"):
                        raise ValueError("A template font is invalid.")
                    ImageFont.truetype(BytesIO(payload), 24).getbbox("Clippo")
                else:
                    raise ValueError("The bundle contains an unsupported asset type.")
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("The bundle contains an invalid asset name.")
                files[id] = (kind, suffix, name[:120], payload)
            return manifest, files
    except (BadZipFile, OSError, Image.DecompressionBombError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        raise ValueError("Invalid template bundle.") from exc


def publish_files(db, settings, items, published):
    ids = {}
    settings.require_space(sum(len(item[3]) for item in items.values()))
    for id, (kind, suffix, name, data) in items.items():
        local_id = new_id()
        path = settings.media_path(kind, local_id, suffix)
        with path.open("xb") as file:
            published.append(path)
            file.write(data)
        db.add(LibraryAsset(id=local_id, kind=kind, name=name, suffix=suffix,
                            sha256=hashlib.sha256(data).hexdigest(), bytes=len(data)))
        ids[id] = local_id
    db.flush()
    return ids

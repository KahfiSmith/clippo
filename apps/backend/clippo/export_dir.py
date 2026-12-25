"""Optional local export folder for saving finished MP4 clips without affecting browser defaults."""

import json
import logging
import os
import re
import shutil
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .db import Asset, Export

SETTINGS_FILE = "export-settings.json"
log = logging.getLogger(__name__)


class ExportFolderSettings(BaseModel):
    export_dir: str | None = Field(default=None, max_length=1024)
    auto_save: bool = True


class SaveExportResult(BaseModel):
    saved_path: str


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w -]", "", name).strip()[:100]
    return cleaned or "Clippo clip"


def _settings_path(storage_root: Path) -> Path:
    return storage_root / SETTINGS_FILE


def read_export_settings(storage_root: Path) -> ExportFolderSettings:
    path = _settings_path(storage_root)
    if not path.is_file():
        return ExportFolderSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ExportFolderSettings.model_validate(data)
    except (OSError, ValueError):
        return ExportFolderSettings()


def resolve_export_dir(raw: str | None) -> Path | None:
    if raw is None or not raw.strip():
        return None
    expanded = Path(raw.strip()).expanduser()
    if not expanded.is_absolute():
        raise ValueError("Enter a full folder path (for example /home/user/Videos/Clippo).")
    if expanded.exists() and not expanded.is_dir():
        raise ValueError("That path exists and is not a folder.")
    expanded.mkdir(parents=True, exist_ok=True)
    resolved = expanded.resolve()
    if not os.access(resolved, os.W_OK):
        raise ValueError("That folder is not writable.")
    return resolved


def write_export_settings(storage_root: Path, values: ExportFolderSettings) -> ExportFolderSettings:
    resolved = resolve_export_dir(values.export_dir)
    saved = ExportFolderSettings(
        export_dir=str(resolved) if resolved is not None else None,
        auto_save=values.auto_save,
    )
    target = _settings_path(storage_root)
    part = target.with_suffix(".json.part")
    part.write_text(saved.model_dump_json(indent=2), encoding="utf-8")
    part.replace(target)
    return saved


def copy_export_to_folder(source_path: Path, target_dir: Path, clip_name: str) -> Path:
    if not source_path.is_file():
        raise FileNotFoundError("The exported video file is missing.")
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename(clip_name)
    candidate = target_dir / f"{stem}.mp4"
    counter = 2
    while candidate.exists():
        candidate = target_dir / f"{stem} ({counter}).mp4"
        counter += 1
    part = target_dir / f".{candidate.name}.part"
    try:
        shutil.copyfile(source_path, part)
        part.replace(candidate)
    finally:
        part.unlink(missing_ok=True)
    return candidate


def auto_save_export(storage_root: Path, source_path: Path, clip_name: str) -> Path | None:
    """Copy a newly completed export to the configured folder, if auto-save is enabled."""
    try:
        config = read_export_settings(storage_root)
        if not config.auto_save or not config.export_dir:
            return None
        target_dir = resolve_export_dir(config.export_dir)
        if target_dir is None:
            return None
        return copy_export_to_folder(source_path, target_dir, clip_name)
    except Exception:
        log.warning("Could not auto-save export %r to configured folder", clip_name, exc_info=True)
        return None


def register(api, engine, settings):
    from .api import ApiError, required

    @api.get("/settings/export-folder", response_model=ExportFolderSettings)
    def get_export_folder():
        return read_export_settings(settings.root)

    @api.put("/settings/export-folder", response_model=ExportFolderSettings)
    def set_export_folder(values: ExportFolderSettings):
        try:
            return write_export_settings(settings.root, values)
        except (OSError, ValueError) as exc:
            raise ApiError(422, "invalid_export_dir", str(exc)) from exc

    @api.post("/exports/{export_id}/save", response_model=SaveExportResult)
    def save_export(export_id: str):
        config = read_export_settings(settings.root)
        if not config.export_dir:
            raise ApiError(409, "export_dir_unset", "Set an export folder in Settings first.")
        try:
            target_dir = resolve_export_dir(config.export_dir)
        except (OSError, ValueError) as exc:
            raise ApiError(422, "invalid_export_dir", str(exc)) from exc
        with Session(engine) as db:
            item = required(db, Export, export_id)
            if not item.asset_id:
                raise ApiError(409, "export_not_ready", "Wait for the export to finish before saving.")
            asset = required(db, Asset, item.asset_id)
            source_path = settings.media_path(asset.kind, asset.id)
            clip_name = item.name
        try:
            saved = copy_export_to_folder(source_path, target_dir, clip_name)
        except OSError as exc:
            raise ApiError(500, "save_failed", f"Could not save the clip to {target_dir}.") from exc
        return SaveExportResult(saved_path=str(saved))

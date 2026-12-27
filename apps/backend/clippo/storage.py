"""Settings and managed media paths shared by the API and worker."""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

REPO = Path(__file__).resolve().parents[3]
MAX_UPLOAD = 8 * 1024**3
DISK_RESERVE = 512 * 1024**2
MEDIA_DIRECTORIES = ("sources", "proxies", "exports", "segments", "temp", "images", "fonts", "thumbnails")
MEDIA_SUFFIXES = (".upload", ".mp4", ".png", ".ttf", ".otf", ".jpg")


class StorageError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    root: Path
    web_root: Path

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            Path(os.environ.get("CLIPPO_STORAGE", REPO / "storage")).resolve(),
            Path(os.environ.get("CLIPPO_WEB_ROOT", REPO / "apps/web/build")).resolve(),
        )

    def prepare(self) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (self.root / "clippo.db").is_symlink():
            raise StorageError("The Clippo database cannot be a symlink.")
        for directory in MEDIA_DIRECTORIES:
            target = self.root / directory
            target.mkdir(mode=0o700, exist_ok=True)
            if target.is_symlink():
                raise StorageError("A managed storage directory cannot be a symlink.")

    def media_path(self, directory: str, id_: str, suffix: str = ".mp4") -> Path:
        if directory not in MEDIA_DIRECTORIES or suffix not in MEDIA_SUFFIXES:
            raise StorageError("Invalid managed media path.")
        if str(UUID(id_)) != id_:
            raise StorageError("Invalid managed media ID.")
        folder = self.root / directory
        path = folder / f"{id_}{suffix}"
        if folder.is_symlink() or path.is_symlink():
            raise StorageError("A managed media path cannot be a symlink.")
        return path

    def require_space(self, size: int) -> None:
        if shutil.disk_usage(self.root).free < size + DISK_RESERVE:
            raise StorageError("Free up disk space in Clippo storage and try again.")

"""Create, verify, or restore an offline Clippo backup without overwriting data."""

import argparse
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from .storage import MEDIA_DIRECTORIES, Settings


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def media_files(snapshot):
    with sqlite3.connect(snapshot) as db:
        for id, kind in db.execute("SELECT id, kind FROM assets"):
            yield kind, id, ".upload" if kind == "sources" else ".mp4"
        for id, kind, suffix in db.execute("SELECT id, kind, suffix FROM library_assets"):
            yield kind, id, suffix


def create(settings, target):
    if target.exists() or target.is_relative_to(settings.root):
        raise ValueError("Choose a new backup directory outside Clippo storage.")
    target.parent.mkdir(parents=True, exist_ok=True)
    source = settings.root / "clippo.db"
    if not source.is_file() or source.is_symlink():
        raise ValueError("Clippo's database is unavailable.")
    with TemporaryDirectory(prefix=".clippo-backup-", dir=target.parent) as scratch:
        staged = Path(scratch) / "backup"
        staged.mkdir()
        database = staged / "clippo.db"
        lock = sqlite3.connect(source, timeout=5)
        try:
            lock.execute("BEGIN IMMEDIATE")
            if lock.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running','cancel_requested')").fetchone():
                raise ValueError("Wait for the queue to finish before backing up.")
            with sqlite3.connect(source) as reader, sqlite3.connect(database) as writer:
                reader.backup(writer)
            manifest = {"clippo.db": hash_file(database)}
            for kind, id, suffix in media_files(database):
                if kind not in MEDIA_DIRECTORIES or kind == "temp":
                    raise ValueError("A stored asset has an invalid kind.")
                origin = settings.media_path(kind, id, suffix)
                if not origin.is_file():
                    raise ValueError(f"A referenced {kind} asset is missing.")
                relative = origin.relative_to(settings.root)
                dest = staged / relative
                dest.parent.mkdir(exist_ok=True)
                shutil.copyfile(origin, dest)
                manifest[relative.as_posix()] = hash_file(dest)
            (staged / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
            staged.rename(target)
        finally:
            lock.close()


def verify(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    if not isinstance(manifest, dict) or "clippo.db" not in manifest:
        raise ValueError("The backup manifest has no Clippo database.")
    for relative, digest in manifest.items():
        file = directory / relative
        if (Path(relative).is_absolute() or ".." in Path(relative).parts
                or file.is_symlink() or file.resolve() != file or not file.is_file()
                or hash_file(file) != digest):
            raise ValueError(f"Backup file missing or inconsistent: {relative}")
    database = directory / "clippo.db"
    with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("The backed-up SQLite database failed its integrity check.")
    expected = {"clippo.db", *(f"{kind}/{id}{suffix}" for kind, id, suffix in media_files(database))}
    if set(manifest) != expected:
        raise ValueError("The backup does not match the database's registered assets.")
    return manifest


def restore(directory, target):
    files = verify(directory)
    if target.exists():
        raise ValueError("Restore into a new directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".clippo-restore-", dir=target.parent) as scratch:
        staged = Path(scratch) / "storage"
        staged.mkdir()
        for relative in files:
            dest = staged / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(directory / relative, dest)
        staged.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("create", "verify", "restore"))
    parser.add_argument("backup", type=Path)
    parser.add_argument("--target", type=Path)
    args = parser.parse_args()
    path = args.backup.resolve()
    try:
        if args.operation == "create":
            create(Settings.from_env(), path)
        elif args.operation == "restore":
            if args.target is None:
                parser.error("restore requires --target")
            restore(path, args.target.resolve())
        else:
            verify(path)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Backup {args.operation} completed.")


if __name__ == "__main__":
    main()

"""Local queue controls, diagnostics, and two-step orphan cleanup."""

import asyncio
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from uuid import UUID

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .contracts import ExportView, JobView
from .db import Asset, Export, Job, Source
from .storage import DISK_RESERVE, MAX_UPLOAD, StorageError
from .worker_health import worker_status

ACTIVE = ("queued", "running", "cancel_requested")
CLEANUP_AGE = 300


class WorkerStatus(BaseModel):
    online: bool
    last_seen: int | None


class CleanupItem(BaseModel):
    path: str
    bytes: int


class CleanupPreview(BaseModel):
    stamp: str
    items: list[CleanupItem]
    bytes: int
    active: bool


class CleanupInput(BaseModel):
    stamp: str


def cleanup_items(db, settings):
    active = bool(db.scalar(select(Job.id).where(Job.state.in_(ACTIVE)).limit(1)))
    items = []
    if not active:
        registered = set(db.scalars(select(Asset.id)))
        source_ids = set(db.scalars(select(Source.id)))
        cutoff = time.time() - CLEANUP_AGE
        directories = {"temp": ".mp4", "proxies": ".mp4", "exports": ".mp4", "segments": ".mp4",
                       "sources": ".upload", "thumbnails": ".jpg"}
        for directory, suffix in directories.items():
            folder = settings.root / directory
            if folder.is_symlink():
                continue
            for candidate in folder.glob(f"*{suffix}"):
                try:
                    id = str(UUID(candidate.stem))
                    if candidate.stem != id or id in registered or (directory == "sources" and id in source_ids):
                        continue
                    path = settings.media_path(directory, id, suffix)
                    stat = path.stat()
                    if path.is_file() and stat.st_mtime < cutoff:
                        items.append(CleanupItem(path=f"{directory}/{candidate.name}", bytes=stat.st_size))
                except (FileNotFoundError, ValueError, StorageError):
                    continue
    items.sort(key=lambda item: item.path)
    stamp = hashlib.sha256(json.dumps([item.model_dump() for item in items]).encode()).hexdigest()
    return CleanupPreview(items=items, bytes=sum(item.bytes for item in items), active=active, stamp=stamp)


def register(api, engine, settings):
    from .api import ApiError, current_source, export_view, required
    from .db import Source
    from .providers import asr_available

    def jobs_snapshot():
        with Session(engine) as db:
            jobs = db.scalars(select(Job).order_by(Job.created_at.desc()).limit(100))
            return [JobView.model_validate(job).model_dump() for job in jobs]

    @api.get("/jobs/events")
    async def job_events(request: Request):
        async def stream():
            previous = ""
            while not await request.is_disconnected():
                value = json.dumps(await run_in_threadpool(jobs_snapshot), separators=(",", ":"))
                if value != previous:
                    yield f"event: jobs\ndata: {value}\n\n"
                    previous = value
                else:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(2)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @api.get("/jobs", response_model=list[JobView])
    def all_jobs():
        return jobs_snapshot()

    @api.post("/jobs/{id}/cancel", response_model=JobView)
    def cancel_job(id: str):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            job = required(db, Job, id)
            if job.state == "queued":
                job.state = job.stage = "cancelled"
            elif job.state == "running":
                job.state = job.stage = "cancel_requested"
            elif job.state not in ("cancel_requested", "cancelled"):
                raise ApiError(409, "job_finished", "This job already finished.")
            return JobView.model_validate(job)

    @api.post("/jobs/{id}/retry", response_model=JobView)
    def retry_job(id: str):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            job = required(db, Job, id)
            if job.state not in ("failed", "cancelled"):
                raise ApiError(409, "job_not_retryable", "Retry a failed or cancelled job.")
            if job.kind == "import":
                source = required(db, Source, job.source_id)
                if current_source(db, source.project_id).id != source.id:
                    raise ApiError(409, "source_replaced", "This project already has a newer import.")
            job.state = job.stage = "queued"
            job.error = job.lease_token = job.lease_until = None
            job.attempts = 0
            job.progress_percent = None
            return JobView.model_validate(job)

    @api.get("/exports", response_model=list[ExportView])
    def export_history():
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            return [export_view(db, item) for item in db.scalars(
                select(Export).order_by(Export.created_at.desc()).limit(100))]

    @api.get("/worker/status", response_model=WorkerStatus)
    def worker_presence():
        with Session(engine) as db:
            online, seen = worker_status(db)
            return WorkerStatus(online=online, last_seen=seen)

    @api.get("/diagnostics")
    def diagnostics():
        with Session(engine) as db:
            size = db.scalar(select(func.sum(Asset.bytes))) or 0
        flags = {name: shutil.which(name) is not None for name in ("ffmpeg", "ffprobe")}
        if flags["ffmpeg"]:
            try:
                encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], check=True,
                                          capture_output=True, timeout=5).stdout
                flags["h264"] = b"libx264" in encoders
            except (OSError, subprocess.SubprocessError):
                flags["h264"] = False
        return {
            "tools": flags, "used_bytes": size, "free_bytes": shutil.disk_usage(settings.root).free,
            "upload_limit": MAX_UPLOAD, "disk_reserve": DISK_RESERVE, "offline_asr": asr_available(),
        }

    @api.get("/storage/cleanup", response_model=CleanupPreview)
    def preview_cleanup():
        with Session(engine) as db:
            return cleanup_items(db, settings)

    @api.post("/storage/cleanup", response_model=CleanupPreview)
    def clear_orphans(values: CleanupInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            preview = cleanup_items(db, settings)
            if preview.active or preview.stamp != values.stamp:
                raise ApiError(409, "cleanup_changed", "Inspect the current cleanup preview and try again.")
            for item in preview.items:
                relative = Path(item.path)
                settings.media_path(relative.parent.name, relative.stem, relative.suffix).unlink(missing_ok=True)
            return preview

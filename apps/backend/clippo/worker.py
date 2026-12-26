"""Run one media job at a time from the local SQLite queue."""

import errno
import hashlib
import logging
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .contracts import MediaFacts
from .db import Asset, Export, Job, Source, new_id, open_engine
from .library_fonts import library_path
from .media import MediaError, probe, transcode, validate_output
from .storage import Settings, StorageError
from .worker_health import mark_present
from .youtube_projects import check_attached_duration

LEASE_SECONDS = 30
MAX_ATTEMPTS = 2
log = logging.getLogger(__name__)


class LeaseLost(Exception):
    pass


class JobCancelled(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    job_id: str
    token: str
    kind: str
    source_id: str


def claim_job(engine: Engine) -> Claim | None:
    now = int(time.time())
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        expired = db.scalars(select(Job).where(Job.state.in_(("running", "cancel_requested")), Job.lease_until <= now))
        for job in expired:
            job.state = ("cancelled" if job.state == "cancel_requested"
                         else "queued" if job.attempts < MAX_ATTEMPTS else "failed")
            job.stage = job.state
            job.error = "Processing was interrupted twice." if job.state == "failed" else None
            job.lease_token = job.lease_until = None
            if job.state == "queued":
                job.progress_percent = None
        db.flush()
        if db.scalar(select(Job.id).where(Job.state.in_(("running", "cancel_requested"))).limit(1)):
            return None
        job = db.scalar(select(Job).where(Job.state == "queued").order_by(Job.created_at).limit(1))
        if job is None:
            return None
        job.state, job.stage = "running", "starting"
        job.attempts += 1
        job.lease_token = new_id()
        job.lease_until = now + LEASE_SECONDS
        return Claim(job.id, job.lease_token, job.kind, job.source_id)


def update_lease(engine: Engine, claim: Claim, **values) -> None:
    now = int(time.time())
    with Session(engine) as db, db.begin():
        result = db.execute(update(Job).where(
            Job.id == claim.job_id, Job.state == "running",
            Job.lease_token == claim.token, Job.lease_until > now,
        ).values({"lease_until": now + LEASE_SECONDS, **values}))
        if result.rowcount != 1:
            require_lease(db, claim)
            raise LeaseLost
        mark_present(db)


def require_lease(db: Session, claim: Claim) -> Job:
    job = db.get(Job, claim.job_id)
    if (job is None or job.lease_token != claim.token or job.lease_until is None
            or job.lease_until <= int(time.time())):
        raise LeaseLost
    if job.state == "cancel_requested":
        raise JobCancelled
    if job.state != "running":
        raise LeaseLost
    return job


def cancelled(engine, claim):
    with Session(engine) as db, db.begin():
        db.execute(update(Job).where(Job.id == claim.job_id, Job.lease_token == claim.token,
                   Job.state == "cancel_requested").values(state="cancelled", stage="cancelled",
                                                         lease_token=None, lease_until=None, error=None))


def file_hash(path: Path, heartbeat: Callable[[], None]) -> str:
    digest = hashlib.sha256()
    check_at = time.monotonic() + 4
    with path.open("rb") as item:
        while block := item.read(1024 * 1024):
            digest.update(block)
            if time.monotonic() >= check_at:
                heartbeat()
                check_at = time.monotonic() + 4
    return digest.hexdigest()


def run_job(engine: Engine, settings: Settings, claim: Claim) -> None:
    stage = settings.media_path("temp", claim.token)
    source_path = settings.media_path("sources", claim.source_id, ".upload")
    importing = claim.kind == "import"
    directory = "proxies" if importing else "exports"
    final = settings.media_path(directory, claim.token)
    document = None
    library = {}
    caption_words = []
    moved = False
    committed = False

    def heartbeat() -> None:
        update_lease(engine, claim)

    def report(percent: int) -> None:
        update_lease(engine, claim, progress_percent=percent)

    try:
        with Session(engine) as db:
            source = db.get(Source, claim.source_id)
            if source is None or not source_path.is_file():
                raise MediaError("The original video is missing from Clippo storage.")
            if importing:
                start_ms = 0
            else:
                item = db.scalars(select(Export).where(Export.job_id == claim.job_id)).one()
                job_row = db.get(Job, claim.job_id)
                job_config = dict(job_row.config) if job_row and job_row.config else {}
                document = item.document
                resolution = item.resolution
                if document:
                    from .editor import Document, assets_for
                    model = Document.model_validate(document)
                    library = assets_for(db, model)
                    if model.captions:
                        from .captions import project_words
                        caption_words = project_words(db, model.captions, source.id, item.start_ms, item.end_ms)
                start_ms = item.start_ms
                duration_ms = item.end_ms - item.start_ms
                facts = MediaFacts.model_validate(source.metadata_json)
                original = db.get(Asset, source.original_id)
                expected_hash = original.sha256 if original else None

        if importing:
            update_lease(engine, claim, stage="probing")
            facts = probe(source_path, heartbeat)
            duration_ms = facts.duration_ms
            with Session(engine) as db:
                check_attached_duration(db, claim.source_id, duration_ms)
            digest = file_hash(source_path, heartbeat)
        else:
            update_lease(engine, claim, stage="checking_source")
            if not expected_hash or file_hash(source_path, heartbeat) != expected_hash:
                raise MediaError("The original video was changed. Reimport it in a new project.")
        # The encoder limits output bitrate. Reserve space for that bound plus headroom.
        settings.require_space(duration_ms * (300 if importing else 2100) + 8 * 1024**2)
        update_lease(engine, claim, stage="creating_proxy" if importing else "encoding", progress_percent=0)
        if document:
            from .editor_render import render
            paths = {}
            for id, asset in library.items():
                path = library_path(settings, asset)
                if not path.is_file() or file_hash(path, heartbeat) != asset.sha256:
                    raise MediaError("An editor asset is missing or has changed.")
                paths[id] = path
            track = None
            if document.get("captions"):
                from .captions import CaptionStyle, Painter, atlas
                style = CaptionStyle.model_validate(document["captions"])

                def track(directory, width, height):
                    painter = Painter(caption_words, style, width, height, paths.get(style.font_id))
                    return atlas(painter, duration_ms, directory, heartbeat)

            crop_x_expr = None
            tracking_layout = job_config.get("layout")
            if not importing and tracking_layout in ("auto", "person"):
                from .speaker_track import crop_x_expression, track_reframe

                update_lease(engine, claim, stage="tracking")
                segments = track_reframe(
                    source_path, start_ms, duration_ms, settings.root, heartbeat,
                    fallback_x=document["layers"][0].get("anchor_x", .5),
                    visual_only=tracking_layout == "person",
                )
                crop_x_expr = crop_x_expression(segments)

            render(source_path, stage, heartbeat, start_ms, duration_ms, document, paths, track, resolution, report=report, crop_x_expr=crop_x_expr)
        else:
            transcode(source_path, stage, heartbeat, duration_ms, start_ms=start_ms, proxy=importing, report=report)
        update_lease(engine, claim, stage="verifying")
        validate_output(stage, heartbeat, facts, duration_ms)
        output_asset = Asset(id=claim.token, kind=directory, bytes=stage.stat().st_size)

        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            job = require_lease(db, claim)
            db.add(output_asset)
            if importing:
                check_attached_duration(db, claim.source_id, duration_ms)
                db.add(Asset(id=claim.source_id, kind="sources", bytes=source_path.stat().st_size,
                             sha256=digest))
                db.flush()
                source = db.get(Source, claim.source_id)
                source.original_id = claim.source_id
                source.proxy_id = output_asset.id
                source.metadata_json = facts.model_dump()
            else:
                db.flush()
                item = db.scalars(select(Export).where(Export.job_id == job.id)).one()
                item.asset_id = output_asset.id
            stage.rename(final)
            moved = True
            job.state, job.stage = "succeeded", "ready"
            job.progress_percent = 100
            job.lease_token = job.lease_until = None
            export_name = None if importing else item.name
        committed = True
        if not importing and export_name:
            from .export_dir import auto_save_export
            auto_save_export(settings.root, final, export_name)
    finally:
        stage.unlink(missing_ok=True)
        if moved and not committed:
            final.unlink(missing_ok=True)


def work_once(engine: Engine, settings: Settings) -> bool:
    claim = claim_job(engine)
    if claim is None:
        return False
    try:
        if claim.kind == "analyze":
            from .analysis import process
            process(engine, claim, update_lease, require_lease)
        elif claim.kind == "transcribe":
            from .providers import process_transcription
            process_transcription(engine, settings, claim, update_lease, require_lease)
        elif claim.kind == "youtube_clip":
            from .youtube_clip import process_youtube_clip
            process_youtube_clip(engine, settings, claim, update_lease, require_lease)
        elif claim.kind in ("import", "render"):
            run_job(engine, settings, claim)
        else:
            raise MediaError("This job type is unavailable in the current build.")
    except JobCancelled:
        cancelled(engine, claim)
    except LeaseLost:
        log.info("Job lease expired: %s", claim.job_id)
    except Exception as exc:
        if isinstance(exc, (MediaError, StorageError)):
            message = str(exc)
        elif isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            message = "Free up disk space in Clippo storage and try again."
        else:
            log.exception("Job failed: %s", claim.job_id)
            message = "Media processing failed. Check the worker log and try again."
        try:
            update_lease(engine, claim, state="failed", stage="failed", error=message,
                         lease_token=None, lease_until=None)
        except JobCancelled:
            cancelled(engine, claim)
        except LeaseLost:
            log.info("Job lease expired: %s", claim.job_id)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    def shutdown(_signal, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, shutdown)
    settings = Settings.from_env()
    settings.prepare()
    engine = open_engine(settings)
    next_heartbeat = 0.0
    try:
        while True:
            if time.monotonic() >= next_heartbeat:
                with Session(engine) as db, db.begin():
                    mark_present(db)
                next_heartbeat = time.monotonic() + 3
            if not work_once(engine, settings):
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

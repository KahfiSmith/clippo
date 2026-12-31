"""Local-only API and production web entry point."""

import errno
import hashlib
import hmac
import re
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import APIRouter, FastAPI, Path as PathParam, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import ClientDisconnect

from . import contracts as c
from .db import (
    Asset, Clip, Export, Job, Project, Source, Transcript, TranscriptSegment,
    TranscriptWord, YouTubeClipMedia, YouTubeSource, new_id, open_engine,
)
from .editor import snapshot
from .project_admin import live_project
from .storage import MAX_UPLOAD, Settings, StorageError
from .transcript_store import save_version
from .transcripts import MAX_SEGMENTS, MAX_TRANSCRIPT_BYTES, TranscriptError, TranscriptFormat, parse_transcript
from .youtube_projects import transcript_duration

BINARY_UPLOAD = {"requestBody": {"required": True, "content": {
    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
}}}
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]
PageLimit = Annotated[int, Query(ge=1, le=100)]


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def error_response(exc: ApiError, *, details: dict | None = None) -> JSONResponse:
    return JSONResponse(
        {"code": exc.code, "message": exc.message, "details": details or {},
         "retryable": exc.status in (503, 507), "request_id": new_id()},
        status_code=exc.status,
    )


def required(db: Session, model, id_: str):
    item = db.get(model, id_)
    if item is None:
        raise ApiError(404, "not_found", "This item could not be found.")
    return item


def binary_upload_length(request: Request, limit: int, label: str, max_size: str) -> int:
    if request.headers.get("content-type") != "application/octet-stream":
        raise ApiError(415, "invalid_upload", f"Send a {label} with application/octet-stream.")
    raw_length = request.headers.get("content-length", "")
    if not re.fullmatch(r"[0-9]{1,12}", raw_length):
        raise ApiError(411, "length_required", f"The {label} size is required.")
    size = int(raw_length)
    if not 0 < size <= limit:
        raise ApiError(413, "invalid_size", f"Choose a non-empty {label} no larger than {max_size}.")
    return size


async def binary_upload_blocks(request: Request, length: int) -> AsyncIterator[bytes]:
    size = 0
    try:
        async for block in request.stream():
            size += len(block)
            if size > length:
                raise ApiError(413, "invalid_size", "The upload exceeds its stated size.")
            yield block
    except ClientDisconnect as exc:
        raise ApiError(400, "incomplete_upload", "The upload was interrupted.") from exc
    if size != length:
        raise ApiError(400, "incomplete_upload", "The upload stopped before the file was complete.")


def transcript_view(item: Transcript) -> c.TranscriptView:
    if not item.estimated_word_count:
        quality = "provided"
    elif item.estimated_word_count == item.word_count:
        quality = "estimated"
    else:
        quality = "mixed"
    return c.TranscriptView(
        id=item.id, version=item.version, name=item.name, format=item.format,
        language=item.language or None, created_at=item.created_at,
        segment_count=item.segment_count, word_count=item.word_count,
        estimated_word_count=item.estimated_word_count, timing_quality=quality,
        has_overlaps=item.has_overlaps,
    )


def ready_source_duration(source: Source) -> int:
    if source.metadata_json is None or source.proxy_id is None:
        raise ApiError(409, "source_not_ready", "Wait for the source preview to finish.")
    return source.metadata_json["duration_ms"]


def current_source(db: Session, project_id: str) -> Source | None:
    return db.scalar(
        select(Source).where(Source.project_id == project_id)
        .order_by(Source.created_at.desc()).limit(1)
    )


def source_job(db: Session, source_id: str) -> Job | None:
    return db.scalars(
        select(Job).where(Job.source_id == source_id, Job.kind == "import")
    ).one_or_none()


def source_view(db: Session, source: Source) -> c.SourceView:
    job = source_job(db, source.id)
    youtube = db.get(YouTubeSource, source.id)
    return c.SourceView(
        id=source.id, name=source.name, metadata=source.metadata_json,
        proxy_id=source.proxy_id, job=c.JobView.model_validate(job) if job else None,
        youtube=c.YouTubeSourceView.model_validate(youtube) if youtube else None,
    )


def export_view(db: Session, item: Export) -> c.ExportView:
    job = required(db, Job, item.job_id)
    return c.ExportView(
        id=item.id, clip_id=item.clip_id, asset_id=item.asset_id, name=item.name,
        revision=item.revision, job=c.JobView.model_validate(job),
        subtitles_editable=bool(item.asset_id and job.kind == "youtube_clip" and db.get(YouTubeClipMedia, item.clip_id)),
    )


def check_trim(source: Source, values: c.TrimInput) -> None:
    duration = ready_source_duration(source)
    if not values.start_ms < values.end_ms <= duration:
        raise ApiError(422, "invalid_trim", "The trim must be within the source duration.")
    if values.end_ms - values.start_ms < 100:
        raise ApiError(422, "invalid_trim", "Choose a trim at least 100 milliseconds long.")


def check_revision(clip: Clip, expected_revision: int) -> None:
    if clip.revision != expected_revision:
        raise ApiError(409, "revision_conflict", "The clip changed. Reload it before editing or exporting.")


def queue_export(db: Session, values: c.ExportInput, *, job_config: dict | None = None) -> c.ExportView:
    clip = required(db, Clip, values.clip_id)
    live_project(db, required(db, Source, clip.source_id).project_id)
    check_revision(clip, values.expected_revision)
    existing = db.scalar(select(Export).join(Job).where(
        Export.clip_id == clip.id, Export.revision == clip.revision,
        Export.resolution == values.resolution, Job.state.not_in(("failed", "cancelled")),
    ))
    if existing:
        return export_view(db, existing)
    job = Job(source_id=clip.source_id, kind="render", config=job_config)
    db.add(job)
    db.flush()
    item = Export(
        clip_id=clip.id, job_id=job.id, name=clip.name, revision=clip.revision,
        start_ms=clip.start_ms, end_ms=clip.end_ms, document=snapshot(db, clip),
        resolution=values.resolution,
    )
    db.add(item)
    db.flush()
    return export_view(db, item)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = open_engine(settings)
    nonce = secrets.token_urlsafe(32)

    @asynccontextmanager
    async def lifespan(_app):
        settings.prepare()
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Clippo Local API", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    api = APIRouter(prefix="/api/v1")

    @app.middleware("http")
    async def local_request(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            host = request.headers.get("host", "")
            if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host):
                return error_response(ApiError(403, "invalid_host", "Use a local Clippo address."))
            if request.headers.get("sec-fetch-site") == "cross-site":
                return error_response(ApiError(403, "cross_site", "Open Clippo directly to access the API."))
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                supplied = request.headers.get("x-clippo-nonce", "").encode()
                if (request.headers.get("origin") != f"http://{host}"
                        or not hmac.compare_digest(supplied, nonce.encode())):
                    return error_response(ApiError(403, "invalid_session", "Refresh Clippo and try again."))
        response = await call_next(request)
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: https://i.ytimg.com/vi/; "
            "media-src 'self'; frame-src https://www.youtube-nocookie.com; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(_request, exc):
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_request, exc):
        fields = []
        for issue in exc.errors()[:10]:
            # Validator exception text may contain submitted values. Use only built-in messages.
            kind = issue["type"]
            message = issue["msg"] if kind in {
                "missing", "literal_error", "too_short", "too_long", "less_than", "less_than_equal",
                "greater_than", "greater_than_equal", "string_too_short", "string_too_long",
                "int_type", "int_parsing", "int_from_float", "float_type", "float_parsing", "uuid_parsing",
            } else "Enter a valid value."
            if kind == "json_invalid":
                fields.append({"location": ["body"], "message": "The request contains invalid JSON."})
            else:
                fields.append({"location": issue["loc"], "message": message})
        return error_response(
            ApiError(422, "invalid_input", "Check the submitted fields and try again."),
            details={"fields": fields},
        )

    @app.exception_handler(StorageError)
    async def handle_storage_error(_request, exc):
        return error_response(ApiError(507, "storage_unavailable", str(exc)))

    @api.get("/session", response_model=c.SessionView)
    def read_session(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return c.SessionView(nonce=nonce)

    @api.get("/projects", response_model=list[c.ProjectSummary])
    def projects(trash: bool = False):
        with Session(engine) as db:
            active = Project.trashed_at.is_not(None) if trash else Project.trashed_at.is_(None)
            rows = db.scalars(select(Project).where(active).order_by(Project.created_at.desc()))
            return [c.ProjectSummary.model_validate(project) for project in rows]

    @api.post("/projects", response_model=c.ProjectSummary, status_code=201)
    def create_project(values: c.ProjectInput):
        with Session(engine) as db, db.begin():
            project = Project(name=values.name)
            db.add(project)
            db.flush()
            return c.ProjectSummary.model_validate(project)

    from . import youtube_projects
    youtube_projects.register(api, engine)
    from . import youtube_generator
    youtube_generator.register(api, engine)
    from . import youtube_subtitles
    youtube_subtitles.register(api, engine, settings)

    @api.get("/projects/{project_id}", response_model=c.ProjectView)
    def project_detail(project_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            project = live_project(db, project_id)
            source = current_source(db, project_id)
            clips, exports = [], []
            if source is not None:
                clips = db.scalars(
                    select(Clip).where(Clip.source_id == source.id).order_by(Clip.created_at)
                ).all()
                exports = db.scalars(
                    select(Export).join(Clip).where(Clip.source_id == source.id)
                    .order_by(Export.created_at.desc())
                ).all()
            return c.ProjectView(
                **c.ProjectSummary.model_validate(project).model_dump(),
                source=source_view(db, source) if source else None,
                clips=[c.ClipView.model_validate(clip) for clip in clips],
                exports=[export_view(db, item) for item in exports],
            )

    def check_import_slot(db: Session, project_id: str, matched_reference: bool) -> Source | None:
        live_project(db, project_id)
        previous = current_source(db, project_id)
        if previous is None:
            return None
        job = source_job(db, previous.id)
        reference = db.get(YouTubeSource, previous.id)
        if reference and not previous.proxy_id and (job is None or job.state in {"failed", "cancelled"}):
            if not matched_reference:
                raise ApiError(422, "confirm_reference", "Confirm this is an authorized copy of the same video.")
            return previous
        if reference or (job and job.state != "failed"):
            raise ApiError(409, "source_exists", "This project already has a source video.")
        return None

    def commit_upload(
        project_id: str, source_id: str, name: str, stage: Path, matched_reference: bool,
    ) -> c.ImportReceipt:
        backup = stage.with_suffix(".previous")
        final = None
        published = False
        with Session(engine) as db:
            try:
                db.execute(text("BEGIN IMMEDIATE"))
                previous = check_import_slot(db, project_id, matched_reference)
                if previous is None:
                    db.add(Source(id=source_id, project_id=project_id, name=name))
                    db.flush()
                else:
                    source_id = previous.id
                    previous.name = name
                job = source_job(db, source_id)
                if job is None:
                    job = Job(source_id=source_id, kind="import")
                    db.add(job)
                else:
                    job.state = job.stage = "queued"
                    job.error = job.lease_token = job.lease_until = job.progress_percent = None
                    job.attempts = 0
                db.flush()
                final = settings.media_path("sources", source_id, ".upload")
                if final.exists():
                    backup.hardlink_to(final)
                stage.replace(final)
                published = True
                receipt = c.ImportReceipt(source_id=source_id, job_id=job.id)
                db.commit()
            except Exception:
                if published:
                    if backup.exists():
                        backup.replace(final)
                    else:
                        final.unlink(missing_ok=True)
                else:
                    backup.unlink(missing_ok=True)
                raise
        backup.unlink(missing_ok=True)
        return receipt

    @api.post("/projects/{project_id}/sources/upload", status_code=202, response_model=c.ImportReceipt,
              openapi_extra=BINARY_UPLOAD)
    async def upload_source(
        project_id: str,
        request: Request,
        filename: Annotated[str, Query(min_length=1, max_length=255)],
        matched_reference: bool = False,
    ):
        if not filename.strip() or any(ord(char) < 32 for char in filename):
            raise ApiError(422, "invalid_filename", "Choose a video with a valid filename.")
        limit = binary_upload_length(request, MAX_UPLOAD, "video", "8 GiB")
        with Session(engine) as db:
            check_import_slot(db, project_id, matched_reference)
        settings.require_space(limit)
        source_id = new_id()
        stage = settings.media_path("temp", source_id, ".upload")
        try:
            async with await anyio.open_file(stage, "xb") as output:
                async for block in binary_upload_blocks(request, limit):
                    await output.write(block)
            return await run_in_threadpool(
                commit_upload, project_id, source_id, filename.strip(), stage, matched_reference,
            )
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise StorageError("Free up disk space in Clippo storage and try again.") from exc
            raise
        finally:
            stage.unlink(missing_ok=True)

    @api.get("/sources/{source_id}", response_model=c.SourceView)
    def read_source(source_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            return source_view(db, required(db, Source, source_id))

    def import_transcript(
        source_id: str, filename: str, format_: TranscriptFormat, language: str,
        payload: bytearray, duration: int,
    ) -> tuple[c.TranscriptView, bool]:
        try:
            parsed = parse_transcript(payload, format_, duration)
        except TranscriptError as exc:
            raise ApiError(422, "invalid_transcript", str(exc)) from exc
        digest = hashlib.sha256(payload).hexdigest()
        try:
            with Session(engine) as db, db.begin():
                db.execute(text("BEGIN IMMEDIATE"))
                if transcript_duration(db, required(db, Source, source_id)) != duration:
                    raise ApiError(409, "source_changed", "Reload the source before importing the transcript.")
                item, created = save_version(db, source_id, filename, format_, digest, language, parsed)
                return transcript_view(item), created
        except OperationalError as exc:
            if getattr(exc.orig, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise StorageError("Free up disk space in Clippo storage and try again.") from exc
            raise

    @api.post(
        "/sources/{source_id}/transcripts", response_model=c.TranscriptView, status_code=201,
        responses={200: {"model": c.TranscriptView, "description": "Existing identical transcript"}},
        openapi_extra=BINARY_UPLOAD,
    )
    async def upload_transcript(
        source_id: str, request: Request, response: Response,
        filename: Annotated[str, Query(min_length=1, max_length=255)],
        format: TranscriptFormat,
        language: Annotated[str, Query(max_length=35, pattern=r"^(?:[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*)?$")] = "",
    ):
        if not filename.strip() or any(ord(char) < 32 for char in filename):
            raise ApiError(422, "invalid_filename", "Choose a transcript with a valid filename.")
        size = binary_upload_length(request, MAX_TRANSCRIPT_BYTES, "transcript", "2 MiB")
        with Session(engine) as db:
            duration = transcript_duration(db, required(db, Source, source_id))
        payload = bytearray()
        async for block in binary_upload_blocks(request, size):
            payload.extend(block)
        result, created = await run_in_threadpool(
            import_transcript, source_id, filename.strip(), format, language.lower(), payload, duration,
        )
        if not created:
            response.status_code = 200
        return result

    @api.get("/sources/{source_id}/transcripts", response_model=c.TranscriptPage)
    def list_transcripts(source_id: str, offset: Offset = 0, limit: PageLimit = 20):
        with Session(engine) as db:
            required(db, Source, source_id)
            rows = db.scalars(
                select(Transcript).where(Transcript.source_id == source_id)
                .order_by(Transcript.version.desc()).offset(offset).limit(limit + 1)
            ).all()
            return c.TranscriptPage(
                items=[transcript_view(item) for item in rows[:limit]],
                next_offset=offset + limit if len(rows) > limit else None,
            )

    @api.get("/transcripts/{transcript_id}/segments", response_model=c.TranscriptSegmentPage)
    def list_transcript_segments(transcript_id: str, offset: Offset = 0, limit: PageLimit = 50):
        with Session(engine) as db:
            transcript = required(db, Transcript, transcript_id)
            rows = db.scalars(
                select(TranscriptSegment).where(
                    TranscriptSegment.transcript_id == transcript.id, TranscriptSegment.ordinal >= offset,
                ).order_by(TranscriptSegment.ordinal).limit(limit)
            ).all()
            return c.TranscriptSegmentPage(
                items=[c.TranscriptSegmentView.model_validate(item) for item in rows],
                next_offset=offset + limit if offset + limit < transcript.segment_count else None,
            )

    @api.get(
        "/transcripts/{transcript_id}/segments/{ordinal}/words", response_model=c.TranscriptWordPage,
    )
    def list_transcript_words(
        transcript_id: str, ordinal: Annotated[int, PathParam(ge=0, lt=MAX_SEGMENTS)],
        offset: Offset = 0, limit: PageLimit = 50,
    ):
        with Session(engine) as db:
            segment = db.scalar(select(TranscriptSegment).filter_by(
                transcript_id=transcript_id, ordinal=ordinal,
            ))
            if segment is None:
                raise ApiError(404, "not_found", "This cue could not be found.")
            rows = db.scalars(
                select(TranscriptWord).where(
                    TranscriptWord.segment_id == segment.id, TranscriptWord.ordinal >= offset,
                ).order_by(TranscriptWord.ordinal).limit(limit)
            ).all()
            return c.TranscriptWordPage(
                items=[c.TranscriptWordView.model_validate(item) for item in rows],
                next_offset=offset + limit if offset + limit < segment.word_count else None,
            )

    @api.post("/sources/{source_id}/clips", response_model=c.ClipView, status_code=201)
    def create_clip(source_id: str, values: c.TrimInput):
        with Session(engine) as db, db.begin():
            check_trim(required(db, Source, source_id), values)
            clip = Clip(source_id=source_id, **values.model_dump())
            db.add(clip)
            db.flush()
            return c.ClipView.model_validate(clip)

    @api.get("/clips/{clip_id}/editor", response_model=c.ClipView)
    def read_clip(clip_id: str):
        with Session(engine) as db:
            return c.ClipView.model_validate(required(db, Clip, clip_id))

    @api.put("/clips/{clip_id}/editor", response_model=c.ClipView)
    def edit_clip(clip_id: str, values: c.EditInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            clip = required(db, Clip, clip_id)
            check_revision(clip, values.expected_revision)
            check_trim(required(db, Source, clip.source_id), values)
            clip.name, clip.start_ms, clip.end_ms = values.name, values.start_ms, values.end_ms
            clip.revision += 1
            return c.ClipView.model_validate(clip)

    @api.post("/exports", response_model=c.ExportView, status_code=202)
    def enqueue_export(values: c.ExportInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            return queue_export(db, values)

    @api.post("/exports/batch", response_model=list[c.ExportView], status_code=202)
    def enqueue_batch(values: c.BatchExportInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            return [queue_export(db, value) for value in values.clips]

    @api.get("/exports/{export_id}", response_model=c.ExportView)
    def read_export(export_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            return export_view(db, required(db, Export, export_id))

    from .operations import register as register_operations

    register_operations(api, engine, settings)

    @api.get("/jobs/{job_id}", response_model=c.JobView)
    def read_job(job_id: str):
        with Session(engine) as db:
            return c.JobView.model_validate(required(db, Job, job_id))

    @api.get("/assets/{asset_id}/content", response_class=FileResponse)
    def asset_content(asset_id: str, download: bool = False):
        with Session(engine) as db:
            asset = required(db, Asset, asset_id)
            if asset.kind not in ("proxies", "exports"):
                raise ApiError(404, "not_found", "This item could not be found.")
            path = settings.media_path(asset.kind, asset.id)
            if not path.is_file():
                raise ApiError(404, "asset_missing", "The media is missing from Clippo storage.")
            name = None
            if download and asset.kind == "exports":
                item = db.scalars(select(Export).where(Export.asset_id == asset.id)).one()
                safe_name = re.sub(r"[^\w -]", "", item.name).strip()[:100] or "Clippo clip"
                name = f"{safe_name}.mp4"
            return FileResponse(path, media_type="video/mp4", filename=name)

    from .analysis import register as register_analysis

    from .review import register as register_review

    register_analysis(api, engine)
    register_review(api, engine)
    from .editor import register as register_editor

    register_editor(api, engine, settings)
    from .captions import register as register_captions

    register_captions(api, engine, settings)
    from .templates import register as register_templates

    register_templates(api, engine, settings)
    from .providers import register as register_providers

    register_providers(api, engine)
    from .storyboard import register as register_storyboard

    register_storyboard(api, engine, settings)
    from .project_admin import register as register_project_admin

    register_project_admin(api, engine, settings)
    from .export_dir import register as register_export_dir

    register_export_dir(api, engine, settings)
    app.include_router(api)

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        root = settings.web_root
        file = (root / path).resolve()
        if not file.is_relative_to(root) or path.startswith("api/"):
            raise ApiError(404, "not_found", "This item could not be found.")
        if file.is_file():
            return FileResponse(file)
        if path and not re.fullmatch(
            r"(?:templates|exports(?:/[a-f0-9-]{36}/subtitles)?|settings|projects(?:/(?:new|[a-f0-9-]{36}))?"
            r"|editor/[a-f0-9-]{36})/?", path,
        ):
            raise ApiError(404, "not_found", "This page could not be found.")
        shell = root / "200.html"
        if shell.is_file():
            return FileResponse(shell, media_type="text/html", headers={"Cache-Control": "no-cache"})
        raise ApiError(503, "web_build_missing", "Build the Clippo web app or start the dev server.")

    return app


app = create_app()

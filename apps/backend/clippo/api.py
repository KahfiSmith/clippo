"""Local-only API and production web entry point."""

import errno
import hmac
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import APIRouter, FastAPI, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import ClientDisconnect

from . import contracts as c
from .db import Asset, Clip, Export, Job, Project, Source, new_id, open_engine
from .storage import MAX_UPLOAD, Settings, StorageError


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def error_response(exc: ApiError) -> JSONResponse:
    return JSONResponse(
        {"code": exc.code, "message": exc.message, "details": {},
         "retryable": exc.status in (503, 507), "request_id": new_id()},
        status_code=exc.status,
    )


def required(db: Session, model, id_: str):
    item = db.get(model, id_)
    if item is None:
        raise ApiError(404, "not_found", "This item could not be found.")
    return item


def current_source(db: Session, project_id: str) -> Source | None:
    return db.scalar(
        select(Source).where(Source.project_id == project_id)
        .order_by(Source.created_at.desc()).limit(1)
    )


def source_job(db: Session, source_id: str) -> Job:
    return db.scalars(
        select(Job).where(Job.source_id == source_id, Job.kind == "import")
    ).one()


def source_view(db: Session, source: Source) -> c.SourceView:
    return c.SourceView(
        id=source.id, name=source.name, metadata=source.metadata_json,
        proxy_id=source.proxy_id, job=c.JobView.model_validate(source_job(db, source.id)),
    )


def export_view(db: Session, item: Export) -> c.ExportView:
    return c.ExportView(
        id=item.id, clip_id=item.clip_id, asset_id=item.asset_id, name=item.name,
        revision=item.revision, job=c.JobView.model_validate(db.get(Job, item.job_id)),
    )


def check_trim(source: Source, values: c.TrimInput) -> None:
    if source.metadata_json is None or source.proxy_id is None:
        raise ApiError(409, "source_not_ready", "Wait for the source preview to finish.")
    duration = source.metadata_json["duration_ms"]
    if not values.start_ms < values.end_ms <= duration:
        raise ApiError(422, "invalid_trim", "The trim must be within the source duration.")
    if values.end_ms - values.start_ms < 100:
        raise ApiError(422, "invalid_trim", "Choose a trim at least 100 milliseconds long.")


def check_revision(clip: Clip, expected_revision: int) -> None:
    if clip.revision != expected_revision:
        raise ApiError(409, "revision_conflict", "The clip changed. Reload it before editing or exporting.")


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
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "media-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(_request, exc):
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_request, _exc):
        return error_response(ApiError(422, "invalid_input", "Check the submitted fields and try again."))

    @app.exception_handler(StorageError)
    async def handle_storage_error(_request, exc):
        return error_response(ApiError(507, "storage_unavailable", str(exc)))

    @api.get("/session", response_model=c.SessionView)
    def read_session(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return c.SessionView(nonce=nonce)

    @api.get("/projects", response_model=list[c.ProjectSummary])
    def projects():
        with Session(engine) as db:
            rows = db.scalars(select(Project).order_by(Project.created_at.desc()))
            return [c.ProjectSummary.model_validate(project) for project in rows]

    @api.post("/projects", response_model=c.ProjectSummary, status_code=201)
    def create_project(values: c.ProjectInput):
        with Session(engine) as db, db.begin():
            project = Project(name=values.name)
            db.add(project)
            db.flush()
            return c.ProjectSummary.model_validate(project)

    @api.get("/projects/{project_id}", response_model=c.ProjectView)
    def project_detail(project_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            project = required(db, Project, project_id)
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

    def check_import_slot(db: Session, project_id: str) -> None:
        required(db, Project, project_id)
        previous = current_source(db, project_id)
        if previous is not None and source_job(db, previous.id).state != "failed":
            raise ApiError(409, "source_exists", "This project already has a source video.")

    def commit_upload(project_id: str, source_id: str, name: str, stage: Path) -> c.ImportReceipt:
        final = settings.media_path("sources", source_id, ".upload")
        published = False
        try:
            with Session(engine) as db, db.begin():
                db.execute(text("BEGIN IMMEDIATE"))
                check_import_slot(db, project_id)
                db.add(Source(id=source_id, project_id=project_id, name=name))
                db.flush()
                job = Job(source_id=source_id, kind="import")
                db.add(job)
                db.flush()
                stage.rename(final)
                published = True
                receipt = c.ImportReceipt(source_id=source_id, job_id=job.id)
            return receipt
        except Exception:
            if published:
                final.unlink(missing_ok=True)
            raise

    @api.post("/projects/{project_id}/sources/upload", status_code=202, response_model=c.ImportReceipt,
              openapi_extra={"requestBody": {"required": True, "content": {
                  "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
              }}})
    async def upload_source(
        project_id: str,
        request: Request,
        filename: Annotated[str, Query(min_length=1, max_length=255)],
    ):
        if request.headers.get("content-type") != "application/octet-stream":
            raise ApiError(415, "invalid_upload", "Send a video with application/octet-stream.")
        if not filename.strip() or any(ord(char) < 32 for char in filename):
            raise ApiError(422, "invalid_filename", "Choose a video with a valid filename.")
        raw_length = request.headers.get("content-length", "")
        if not re.fullmatch(r"[0-9]{1,12}", raw_length):
            raise ApiError(411, "length_required", "The video size is required.")
        limit = int(raw_length)
        if not 0 < limit <= MAX_UPLOAD:
            raise ApiError(413, "invalid_size", "Choose a non-empty video no larger than 8 GiB.")
        with Session(engine) as db:
            check_import_slot(db, project_id)
        settings.require_space(limit)
        source_id = new_id()
        stage = settings.media_path("temp", source_id, ".upload")
        size = 0
        try:
            async with await anyio.open_file(stage, "xb") as output:
                async for block in request.stream():
                    size += len(block)
                    if size > limit:
                        raise ApiError(413, "invalid_size", "The uploaded video exceeds its stated size.")
                    await output.write(block)
            if size != limit:
                raise ApiError(400, "incomplete_upload", "The upload stopped before the video was complete.")
            return await run_in_threadpool(commit_upload, project_id, source_id, filename.strip(), stage)
        except ClientDisconnect as exc:
            raise ApiError(400, "incomplete_upload", "The upload was interrupted.") from exc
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
            clip = required(db, Clip, values.clip_id)
            check_revision(clip, values.expected_revision)
            existing = db.scalar(select(Export).join(Job).where(
                Export.clip_id == clip.id, Export.revision == clip.revision, Job.state != "failed",
            ))
            if existing:
                return export_view(db, existing)
            job = Job(source_id=clip.source_id, kind="render")
            db.add(job)
            db.flush()
            item = Export(
                clip_id=clip.id, job_id=job.id, name=clip.name, revision=clip.revision,
                start_ms=clip.start_ms, end_ms=clip.end_ms,
            )
            db.add(item)
            db.flush()
            return export_view(db, item)

    @api.get("/exports/{export_id}", response_model=c.ExportView)
    def read_export(export_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            return export_view(db, required(db, Export, export_id))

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

    app.include_router(api)

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        root = settings.web_root
        file = (root / path).resolve()
        if not file.is_relative_to(root) or path.startswith("api/"):
            raise ApiError(404, "not_found", "This item could not be found.")
        if file.is_file():
            return FileResponse(file)
        if path and not re.fullmatch(r"projects/(?:new|[a-f0-9-]{36})/?", path):
            raise ApiError(404, "not_found", "This page could not be found.")
        shell = root / "200.html"
        if shell.is_file():
            return FileResponse(shell, media_type="text/html", headers={"Cache-Control": "no-cache"})
        raise ApiError(503, "web_build_missing", "Build the Clippo web app or start the dev server.")

    return app


app = create_app()

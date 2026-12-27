"""Rename projects, move them to trash, and remove explicitly confirmed contents."""

from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from .contracts import ProjectInput, ProjectSummary
from .db import (
    Analysis, Asset, Candidate, Clip, ClipGeneration, EditorRevision, Export, Job, Project, Source,
    Transcript, TranscriptSegment, TranscriptWord, YouTubeClipMedia, YouTubeSource, timestamp,
)
from .storage import StorageError

ACTIVE_JOB_STATES = ("queued", "running", "cancel_requested")


class PurgeInput(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=120)


class PurgeResult(BaseModel):
    removed: int
    unavailable: int


def live_project(db, id):
    from .api import ApiError, required

    project = required(db, Project, id)
    if project.trashed_at:
        raise ApiError(410, "project_trashed", "Restore this project from Trash to open it.")
    return project


def require_idle(db, source_ids):
    from .api import ApiError

    if db.scalar(select(Job.id).where(Job.source_id.in_(source_ids),
                  Job.state.in_(ACTIVE_JOB_STATES)).limit(1)):
        raise ApiError(409, "project_busy", "Wait for this project's jobs to finish or cancel them first.")


def remove_rows(db, sources):
    source_ids = [source.id for source in sources]
    clips = select(Clip.id).where(Clip.source_id.in_(source_ids))
    runs = select(Analysis.id).where(Analysis.source_id.in_(source_ids))
    transcripts = select(Transcript.id).where(Transcript.source_id.in_(source_ids))
    segments = select(TranscriptSegment.id).where(TranscriptSegment.transcript_id.in_(transcripts))
    output_ids = db.scalars(select(Export.asset_id).where(
        Export.clip_id.in_(clips), Export.asset_id.is_not(None))).all()
    segment_ids = db.scalars(select(YouTubeClipMedia.asset_id).where(YouTubeClipMedia.clip_id.in_(clips))).all()
    files = {("sources", source.id, ".upload") for source in sources}
    asset_ids = set(output_ids) | set(segment_ids)
    for source in sources:
        if source.original_id:
            asset_ids.add(source.original_id)
        if source.proxy_id:
            asset_ids.add(source.proxy_id)
            files.add(("proxies", source.proxy_id, ".mp4"))
            files.add(("thumbnails", source.proxy_id, ".jpg"))
    files.update(("exports", id, ".mp4") for id in output_ids)
    files.update(("segments", id, ".mp4") for id in segment_ids)
    for statement in (
        delete(Candidate).where(Candidate.analysis_id.in_(runs)),
        delete(Analysis).where(Analysis.source_id.in_(source_ids)),
        delete(Export).where(Export.clip_id.in_(clips)),
        delete(EditorRevision).where(EditorRevision.clip_id.in_(clips)),
        delete(YouTubeClipMedia).where(YouTubeClipMedia.clip_id.in_(clips)),
        delete(Clip).where(Clip.source_id.in_(source_ids)),
        delete(TranscriptWord).where(TranscriptWord.segment_id.in_(segments)),
        delete(TranscriptSegment).where(TranscriptSegment.transcript_id.in_(transcripts)),
        delete(Transcript).where(Transcript.source_id.in_(source_ids)),
        delete(Job).where(Job.source_id.in_(source_ids)),
        delete(ClipGeneration).where(ClipGeneration.source_id.in_(source_ids)),
        delete(YouTubeSource).where(YouTubeSource.source_id.in_(source_ids)),
        delete(Source).where(Source.id.in_(source_ids)),
        delete(Asset).where(Asset.id.in_(asset_ids)),
    ):
        db.execute(statement.execution_options(synchronize_session=False))
    return files


def register(api, engine, settings):
    from .api import ApiError, required

    @api.patch("/projects/{id}", response_model=ProjectSummary)
    def rename(id: str, values: ProjectInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            project = live_project(db, id)
            project.name = values.name
            return ProjectSummary.model_validate(project)

    @api.post("/projects/{id}/trash", response_model=ProjectSummary)
    def trash(id: str):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            project = required(db, Project, id)
            require_idle(db, select(Source.id).where(Source.project_id == id))
            project.trashed_at = project.trashed_at or timestamp()
            return ProjectSummary.model_validate(project)

    @api.post("/projects/{id}/restore", response_model=ProjectSummary)
    def restore(id: str):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            project = required(db, Project, id)
            project.trashed_at = None
            return ProjectSummary.model_validate(project)

    @api.delete("/projects/{id}", response_model=PurgeResult)
    def purge(id: str, values: PurgeInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            project = required(db, Project, id)
            if not project.trashed_at or values.confirm_name != project.name:
                raise ApiError(409, "project_confirmation", "Move the project to Trash and confirm its exact name.")
            sources = db.scalars(select(Source).where(Source.project_id == id)).all()
            require_idle(db, [source.id for source in sources])
            files = remove_rows(db, sources)
            db.delete(project)

        removed = unavailable = 0
        for kind, id, suffix in sorted(files):
            try:
                path: Path = settings.media_path(kind, id, suffix)
                path.unlink()
                removed += 1
            except FileNotFoundError:
                continue
            except (OSError, StorageError):
                unavailable += 1
        return PurgeResult(removed=removed, unavailable=unavailable)

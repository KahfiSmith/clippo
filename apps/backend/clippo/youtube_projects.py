"""YouTube project identity and timing, independent of local media."""

from typing import Annotated

from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .contracts import Name, ProjectSummary
from .db import Project, Source, Transcript, TranscriptSegment, YouTubeSource
from .media import MAX_DURATION_MS, MediaError
from .providers import youtube_id


class YouTubeProjectInput(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    name: Name | None = None


def transcript_duration(db: Session, source: Source, *, cue_end: int = MAX_DURATION_MS) -> int:
    from .api import ready_source_duration

    if not source.proxy_id and db.get(YouTubeSource, source.id):
        return cue_end
    return ready_source_duration(source)


def check_attached_duration(db: Session, source_id: str, duration_ms: int) -> None:
    if db.get(YouTubeSource, source_id) is None:
        return
    last_cue_end = db.scalar(
        select(func.max(TranscriptSegment.end_ms)).join(Transcript)
        .where(Transcript.source_id == source_id)
    )
    if last_cue_end is not None and last_cue_end > duration_ms:
        raise MediaError("The uploaded video ends before the end of an imported transcript. Choose a matching copy.")


def register(api, engine):
    from .api import ApiError

    @api.post("/projects/youtube", response_model=ProjectSummary, status_code=201)
    def create_youtube_project(values: YouTubeProjectInput):
        video_id = youtube_id(values.url)
        if not video_id:
            raise ApiError(422, "invalid_youtube_url", "Paste a valid HTTPS link to a YouTube video.")
        with Session(engine) as db, db.begin():
            project = Project(name=values.name or f"YouTube {video_id}")
            db.add(project)
            db.flush()
            source = Source(project_id=project.id, name=f"YouTube {video_id}")
            db.add(source)
            db.flush()
            db.add(YouTubeSource(source_id=source.id, video_id=video_id))
            return ProjectSummary.model_validate(project)

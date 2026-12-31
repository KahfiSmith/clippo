"""SQLite schema and connection configuration."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, Index, UniqueConstraint, URL, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .storage import Settings


def new_id() -> str:
    return str(uuid4())


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"

    trashed_at: Mapped[str | None]
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=timestamp)


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    kind: Mapped[str]
    bytes: Mapped[int]
    sha256: Mapped[str | None]


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=timestamp)
    original_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"))
    proxy_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"))
    metadata_json: Mapped[dict | None] = mapped_column(JSON)


class YouTubeSource(Base):
    __tablename__ = "youtube_sources"

    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), primary_key=True)
    video_id: Mapped[str]

    @property
    def watch_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


class ClipGeneration(Base):
    __tablename__ = "clip_generations"

    id: Mapped[str] = mapped_column(primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    request: Mapped[dict] = mapped_column(JSON)
    export_ids: Mapped[list[str]] = mapped_column(JSON)


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    name: Mapped[str]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[str] = mapped_column(default=timestamp)


class YouTubeClipMedia(Base):
    __tablename__ = "youtube_clip_media"

    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id"), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id"), unique=True)
    duration_ms: Mapped[int]
    cues: Mapped[list[dict]] = mapped_column(JSON)
    crop_x_expr: Mapped[str | None]


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("jobs_state_created", "state", "created_at"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    kind: Mapped[str]
    state: Mapped[str] = mapped_column(default="queued")
    stage: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    progress_percent: Mapped[int | None]
    lease_token: Mapped[str | None]
    lease_until: Mapped[int | None]
    error: Mapped[str | None]
    config: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=timestamp)

    @property
    def transcript_id(self) -> str | None:
        return (self.config or {}).get("transcript_id") if self.kind == "transcribe" else None


class Export(Base):
    __tablename__ = "exports"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id"), index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"))
    name: Mapped[str]
    revision: Mapped[int]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    document: Mapped[dict | None] = mapped_column(JSON)
    resolution: Mapped[int] = mapped_column(default=720, server_default="720")
    created_at: Mapped[str] = mapped_column(default=timestamp)


class Transcript(Base):
    __tablename__ = "transcripts"
    __table_args__ = (
        UniqueConstraint("source_id", "version", name="transcripts_source_version"),
        UniqueConstraint("source_id", "format", "sha256", "parser_version", "language",
                         name="transcripts_import_identity"),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))
    version: Mapped[int]
    name: Mapped[str]
    format: Mapped[str]
    sha256: Mapped[str]
    parser_version: Mapped[int]
    language: Mapped[str]
    segment_count: Mapped[int]
    word_count: Mapped[int]
    estimated_word_count: Mapped[int]
    has_overlaps: Mapped[bool]
    created_at: Mapped[str] = mapped_column(default=timestamp)


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (
        UniqueConstraint("transcript_id", "ordinal", name="transcript_segments_ordinal"),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    transcript_id: Mapped[str] = mapped_column(ForeignKey("transcripts.id"))
    ordinal: Mapped[int]
    text: Mapped[str]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    word_count: Mapped[int]
    estimated_word_count: Mapped[int]


class TranscriptWord(Base):
    __tablename__ = "transcript_words"

    segment_id: Mapped[str] = mapped_column(ForeignKey("transcript_segments.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    quality: Mapped[str]


def open_engine(settings: Settings) -> Engine:
    engine = create_engine(URL.create("sqlite", database=str(settings.root / "clippo.db")))

    @event.listens_for(engine, "connect")
    def configure(connection, _record):
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA journal_mode = WAL")

    return engine


class Analysis(Base):
    __tablename__ = "analyses"
    __table_args__ = (UniqueConstraint("source_id", "request_key", name="analyses_request"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    transcript_id: Mapped[str] = mapped_column(ForeignKey("transcripts.id"))
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    algorithm: Mapped[str]
    request_key: Mapped[str | None]
    config: Mapped[dict] = mapped_column(JSON)
    outcome: Mapped[str | None]
    sampled: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[str] = mapped_column(default=timestamp)


class Candidate(Base):
    __tablename__ = "candidates"
    __table_args__ = (UniqueConstraint("analysis_id", "rank", name="candidate_rank"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    analysis_id: Mapped[str] = mapped_column(ForeignKey("analyses.id"))
    rank: Mapped[int]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    score: Mapped[float]
    features: Mapped[dict] = mapped_column(JSON)
    reasons: Mapped[list] = mapped_column(JSON)
    excerpt: Mapped[str]
    timing_quality: Mapped[str]
    state: Mapped[str] = mapped_column(default="pending")
    clip_id: Mapped[str | None] = mapped_column(ForeignKey("clips.id"))


class EditorRevision(Base):
    __tablename__ = "editor_revisions"

    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    document: Mapped[dict] = mapped_column(JSON)


class LibraryAsset(Base):
    __tablename__ = "library_assets"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    kind: Mapped[str]
    name: Mapped[str]
    suffix: Mapped[str]
    sha256: Mapped[str]
    bytes: Mapped[int]


class Template(Base):
    __tablename__ = "templates"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str]
    version: Mapped[int] = mapped_column(default=1)
    archived: Mapped[bool] = mapped_column(default=False)


class TemplateVersion(Base):
    __tablename__ = "template_versions"

    template_id: Mapped[str] = mapped_column(ForeignKey("templates.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    layout: Mapped[dict] = mapped_column(JSON)


class WorkerPresence(Base):
    __tablename__ = "worker_presence"

    id: Mapped[str] = mapped_column(primary_key=True)
    seen_at: Mapped[int]

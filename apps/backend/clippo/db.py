"""SQLite schema and connection configuration."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, Index, URL, create_engine, event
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


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    name: Mapped[str]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[str] = mapped_column(default=timestamp)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("jobs_state_created", "state", "created_at"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    kind: Mapped[str]
    state: Mapped[str] = mapped_column(default="queued")
    stage: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    lease_token: Mapped[str | None]
    lease_until: Mapped[int | None]
    error: Mapped[str | None]
    created_at: Mapped[str] = mapped_column(default=timestamp)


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
    created_at: Mapped[str] = mapped_column(default=timestamp)


def open_engine(settings: Settings) -> Engine:
    engine = create_engine(URL.create("sqlite", database=str(settings.root / "clippo.db")))

    @event.listens_for(engine, "connect")
    def configure(connection, _record):
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA journal_mode = WAL")

    return engine

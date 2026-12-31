from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .transcripts import TranscriptFormat, WordQuality

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ProjectInput(BaseModel):
    name: Name


class ProjectSummary(ProjectInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: str
    trashed_at: str | None = None


class TrimInput(BaseModel):
    name: Name
    start_ms: int = Field(ge=0, strict=True)
    end_ms: int = Field(gt=0, strict=True)


class EditInput(TrimInput):
    expected_revision: int = Field(ge=1, strict=True)


class ClipView(TrimInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    revision: int


class MediaFacts(BaseModel):
    duration_ms: int
    width: int
    height: int
    fps: float
    has_audio: bool


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    state: Literal["queued", "running", "succeeded", "failed", "cancel_requested", "cancelled"]
    stage: str
    error: str | None
    progress_percent: int | None = None
    transcript_id: str | None = None


class YouTubeSourceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    watch_url: str


class SourceView(BaseModel):
    id: str
    name: str
    metadata: MediaFacts | None
    proxy_id: str | None
    job: JobView | None
    youtube: YouTubeSourceView | None


class ExportInput(BaseModel):
    clip_id: str
    expected_revision: int = Field(ge=1, strict=True)
    resolution: Literal[720, 1080] = 720


class BatchExportInput(BaseModel):
    clips: list[ExportInput] = Field(min_length=1, max_length=50)


class ExportView(BaseModel):
    id: str
    clip_id: str
    asset_id: str | None
    name: str
    revision: int
    job: JobView
    subtitles_editable: bool = False


class ProjectView(ProjectSummary):
    source: SourceView | None
    clips: list[ClipView]
    exports: list[ExportView]


class ImportReceipt(BaseModel):
    source_id: str
    job_id: str


class SessionView(BaseModel):
    nonce: str


TimingQuality = Literal["provided", "estimated", "mixed"]


class TranscriptView(BaseModel):
    id: str
    version: int
    name: str
    format: TranscriptFormat
    language: str | None
    created_at: str
    segment_count: int
    word_count: int
    estimated_word_count: int
    timing_quality: TimingQuality
    has_overlaps: bool


class TranscriptPage(BaseModel):
    items: list[TranscriptView]
    next_offset: int | None


class TranscriptSegmentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ordinal: int
    text: str
    start_ms: int
    end_ms: int
    word_count: int
    estimated_word_count: int


class TranscriptSegmentPage(BaseModel):
    items: list[TranscriptSegmentView]
    next_offset: int | None


class TranscriptWordView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ordinal: int
    text: str
    start_ms: int
    end_ms: int
    quality: WordQuality


class TranscriptWordPage(BaseModel):
    items: list[TranscriptWordView]
    next_offset: int | None

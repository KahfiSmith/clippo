from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ProjectInput(BaseModel):
    name: Name


class ProjectSummary(ProjectInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: str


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
    state: Literal["queued", "running", "succeeded", "failed"]
    stage: str
    error: str | None


class SourceView(BaseModel):
    id: str
    name: str
    metadata: MediaFacts | None
    proxy_id: str | None
    job: JobView


class ExportInput(BaseModel):
    clip_id: str
    expected_revision: int = Field(ge=1, strict=True)


class ExportView(BaseModel):
    id: str
    clip_id: str
    asset_id: str | None
    name: str
    revision: int
    job: JobView


class ProjectView(ProjectSummary):
    source: SourceView | None
    clips: list[ClipView]
    exports: list[ExportView]


class ImportReceipt(BaseModel):
    source_id: str
    job_id: str


class SessionView(BaseModel):
    nonce: str

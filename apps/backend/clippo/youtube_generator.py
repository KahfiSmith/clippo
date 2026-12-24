"""Generate styled exports from selected moments of an attached local video."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from .captions import CaptionStyle
from .contracts import ExportInput, ExportView, Name, TrimInput
from .db import Clip, ClipGeneration, EditorRevision, Export, Source, YouTubeSource
from .editor import Aspect, Document, Layer, validate_document
from .project_admin import live_project
from .youtube_heatmap import HeatmapView, find_moments

Layout = Literal["center", "split-left", "split-right"]
TITLE_HEIGHT = .11
TITLE_TOP = {"top": .08, "center": (1 - TITLE_HEIGHT) / 2, "bottom": .81}


class TitleOverlay(BaseModel):
    text: Name
    position: Literal["top", "center", "bottom"] = "top"
    background_opacity: int = Field(default=0, ge=0, le=100)


class GenerateInput(BaseModel):
    request_id: UUID
    clips: list[TrimInput] = Field(min_length=1, max_length=10)
    layout: Layout = "center"
    aspect: Aspect = "9:16"
    captions: CaptionStyle | None = None
    title_overlay: TitleOverlay | None = None


def document_for(values: GenerateInput) -> Document:
    layers = [Layer(id="video", kind="video")]
    if values.layout != "center":
        layers[0].h = .75
        layers.append(Layer(
            id="facecam", kind="video", y=.75, h=.25,
            anchor_x=0 if values.layout == "split-left" else 1, anchor_y=1, zoom=1.7,
        ))
    if title := values.title_overlay:
        layers.append(Layer(
            id="title", kind="text", text=title.text, y=TITLE_TOP[title.position], h=TITLE_HEIGHT,
            size=48, background_opacity=title.background_opacity,
        ))
    return Document(aspect=values.aspect, layers=layers, captions=values.captions)


def register(api, engine):
    from .api import ApiError, check_trim, export_view, queue_export, required

    @api.get("/sources/{source_id}/youtube/moments", response_model=HeatmapView)
    def read_moments(
        source_id: str, seconds: Annotated[int, Query(ge=15, le=180)] = 45,
        padding: Annotated[int, Query(ge=0, le=30)] = 0,
        limit: Annotated[int, Query(ge=1, le=10)] = 10,
    ):
        with Session(engine) as db:
            reference = required(db, YouTubeSource, source_id)
            live_project(db, required(db, Source, source_id).project_id)
            video_id = reference.video_id
        return find_moments(video_id, seconds * 1000, padding_ms=padding * 1000, limit=limit)

    @api.post("/sources/{source_id}/generate", response_model=list[ExportView], status_code=202)
    def generate(source_id: str, values: GenerateInput):
        return queue_generation(source_id, values, youtube_only=False)

    @api.post("/sources/{source_id}/youtube/generate", response_model=list[ExportView], status_code=202)
    def generate_youtube(source_id: str, values: GenerateInput):
        return queue_generation(source_id, values, youtube_only=True)

    def queue_generation(source_id: str, values: GenerateInput, *, youtube_only: bool):
        request_id = str(values.request_id)
        payload = values.model_dump(mode="json", exclude={"request_id"})
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            if youtube_only:
                required(db, YouTubeSource, source_id)
            source = required(db, Source, source_id)
            live_project(db, source.project_id)
            previous = db.get(ClipGeneration, request_id)
            if previous:
                saved_input = GenerateInput.model_validate({**previous.request, "request_id": request_id})
                if previous.source_id != source_id or saved_input != values:
                    raise ApiError(409, "generation_conflict", "This request ID has already been used.")
                return [export_view(db, required(db, Export, id)) for id in previous.export_ids]

            document = document_for(values)
            exports = []
            for trim in values.clips:
                check_trim(source, trim)
                clip = Clip(source_id=source_id, **trim.model_dump())
                try:
                    validate_document(db, clip, document, clip.end_ms - clip.start_ms)
                except ValueError as exc:
                    raise ApiError(422, "invalid_document", str(exc)) from exc
                db.add(clip)
                db.flush()
                db.add(EditorRevision(clip_id=clip.id, revision=clip.revision, document=document.model_dump()))
                db.flush()
                exports.append(queue_export(db, ExportInput(clip_id=clip.id, expected_revision=clip.revision)))
            db.add(ClipGeneration(
                id=request_id, source_id=source_id, request=payload, export_ids=[item.id for item in exports],
            ))
            return exports

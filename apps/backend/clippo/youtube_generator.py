"""Generate styled exports from selected moments of an attached local video."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.orm import Session

from .asr_engine import AsrLanguage
from .captions import CaptionOffsetMs, CaptionStyle, Effect as CaptionEffect, HexColor
from .contracts import ExportInput, ExportView, TrimInput
from .db import Clip, ClipGeneration, EditorRevision, Export, Job, Source, Transcript, YouTubeSource
from .editor import Aspect, Document, Layer, TextBackground, validate_document
from .library_fonts import get_font
from .media import MAX_DURATION_MS
from .project_admin import live_project
from .providers import asr_available, resolve_model
from .youtube_clip import MAX_SEGMENT_MS, yt_dlp_path
from .youtube_heatmap import HeatmapView, find_moments

CropAnchor = Literal["center", "left", "right"]
Layout = Literal[CropAnchor, "split-left", "split-right", "auto", "person"]
CROP_ANCHOR_X = {"center": .5, "left": 0.0, "right": 1.0}
TITLE_HEIGHT = .11
TITLE_TOP = {
    "top": .08,
    "center": (1 - TITLE_HEIGHT) / 2,
    "lower": .675 - TITLE_HEIGHT / 2,
    "bottom": .81,
}


class TitleOverlay(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=123)]
    position: Literal["top", "center", "lower", "bottom"] = "top"
    background_opacity: int = Field(default=0, ge=0, le=100)
    background_style: TextBackground | None = None
    size: int | None = Field(default=None, ge=12, le=160)


class GenerateInput(BaseModel):
    request_id: UUID
    clips: list[TrimInput] = Field(min_length=1, max_length=10)
    layout: Layout = "center"
    speaker_fallback: CropAnchor | None = None
    aspect: Aspect = "9:16"
    captions: CaptionStyle | None = None
    title_overlay: TitleOverlay | None = None


class YouTubeCaptionOptions(BaseModel):
    transcript_id: str | None = None
    whisper_model: str | None = Field(default=None, max_length=120)
    language: AsrLanguage | None = None
    font_id: str | None = None
    effect: CaptionEffect = "static"
    fill: HexColor = "#FFFFFF"
    active: HexColor = "#F9DE68"
    stroke: HexColor = "#101116"
    stroke_width: int | None = Field(default=None, ge=0, le=12)
    size: int = Field(default=56, ge=16, le=144)
    background_opacity: int = Field(default=0, ge=0, le=100)
    y: float = Field(default=.78, ge=.12, le=.88)
    max_words: int = Field(default=5, ge=2, le=8)
    offset_ms: CaptionOffsetMs = 0


class YouTubeClipInput(BaseModel):
    request_id: UUID
    clips: list[TrimInput] = Field(min_length=1, max_length=10)
    layout: Layout = "center"
    speaker_fallback: CropAnchor | None = None
    aspect: Aspect = "9:16"
    captions: YouTubeCaptionOptions | None = None
    title_overlay: TitleOverlay | None = None


def document_for(values: GenerateInput) -> Document:
    anchor = (values.speaker_fallback or "center") if values.layout in ("auto", "person") else values.layout
    layers = [Layer(id="video", kind="video", anchor_x=CROP_ANCHOR_X.get(anchor, .5))]
    if values.layout in ("split-left", "split-right"):
        layers[0].h = .75
        layers.append(Layer(
            id="facecam", kind="video", y=.75, h=.25,
            anchor_x=0 if values.layout == "split-left" else 1, anchor_y=1, zoom=1.7,
        ))
    if title := values.title_overlay:
        layers.append(Layer(
            id="title", kind="text", text=title.text, y=TITLE_TOP[title.position], h=TITLE_HEIGHT,
            size=title.size or (36 if title.background_style == "compact" else 48),
            color="#EEEEEE" if title.background_style == "full" else "#FFFFFF",
            background_opacity=title.background_opacity, background_style=title.background_style,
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

    @api.post("/sources/{source_id}/youtube/clips", response_model=list[ExportView], status_code=202)
    def generate_youtube_clips(source_id: str, values: YouTubeClipInput):
        if not yt_dlp_path():
            raise ApiError(409, "downloader_unavailable", "Install yt-dlp on PATH to download YouTube clip segments.")
        caption_payload = None
        if values.captions is not None:
            if not values.captions.transcript_id:
                if not asr_available():
                    raise ApiError(409, "asr_unavailable", "Install faster-whisper (the ASR extra) before requesting automatic subtitles.")
                try:
                    model_name, _ = resolve_model(values.captions.whisper_model)
                except ValueError as exc:
                    raise ApiError(422, "invalid_model", str(exc)) from exc
                caption_payload = {**values.captions.model_dump(), "whisper_model": model_name}
            else:
                caption_payload = values.captions.model_dump()

        request_id = str(values.request_id)
        payload = values.model_dump(mode="json", exclude={"request_id"})
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            reference = required(db, YouTubeSource, source_id)
            source = required(db, Source, source_id)
            live_project(db, source.project_id)
            previous = db.get(ClipGeneration, request_id)
            if previous:
                saved_input = YouTubeClipInput.model_validate({**previous.request, "request_id": request_id})
                if previous.source_id != source_id or saved_input != values:
                    raise ApiError(409, "generation_conflict", "This request ID has already been used.")
                return [export_view(db, required(db, Export, id)) for id in previous.export_ids]

            if caption_payload:
                if font_id := caption_payload.get("font_id"):
                    if get_font(db, font_id) is None:
                        raise ApiError(422, "invalid_font", "Choose a font uploaded to Clippo's library.")
                if transcript_id := caption_payload.get("transcript_id"):
                    transcript = db.get(Transcript, transcript_id)
                    if transcript is None or transcript.source_id != source_id:
                        raise ApiError(422, "invalid_transcript", "Choose a transcript belonging to this source.")

            document = document_for(GenerateInput(
                request_id=values.request_id, clips=values.clips, layout=values.layout,
                speaker_fallback=values.speaker_fallback,
                aspect=values.aspect, captions=None, title_overlay=values.title_overlay,
            ))
            exports = []
            for trim in values.clips:
                if not 0 <= trim.start_ms < trim.end_ms <= MAX_DURATION_MS:
                    raise ApiError(422, "invalid_trim", "Choose a timestamp within the supported 4-hour range.")
                span_ms = trim.end_ms - trim.start_ms
                if span_ms < 100 or span_ms > MAX_SEGMENT_MS:
                    raise ApiError(422, "invalid_trim", "Each YouTube clip segment must be between 0.1 seconds and 10 minutes long.")
                clip = Clip(source_id=source_id, **trim.model_dump())
                db.add(clip)
                db.flush()
                db.add(EditorRevision(clip_id=clip.id, revision=clip.revision, document=document.model_dump()))
                db.flush()
                job = Job(
                    source_id=source_id,
                    kind="youtube_clip",
                    config={
                        "video_id": reference.video_id,
                        "start_ms": trim.start_ms,
                        "end_ms": trim.end_ms,
                        "layout": values.layout,
                        "captions": caption_payload,
                    },
                )
                db.add(job)
                db.flush()
                item = Export(
                    clip_id=clip.id, job_id=job.id, name=clip.name, revision=clip.revision,
                    start_ms=clip.start_ms, end_ms=clip.end_ms, document=document.model_dump(), resolution=720,
                )
                db.add(item)
                db.flush()
                exports.append(export_view(db, item))
            db.add(ClipGeneration(
                id=request_id, source_id=source_id, request=payload, export_ids=[item.id for item in exports],
            ))
            return exports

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
                exports.append(queue_export(
                    db,
                    ExportInput(clip_id=clip.id, expected_revision=clip.revision),
                    job_config={"layout": values.layout} if values.layout in ("auto", "person") else None,
                ))
            db.add(ClipGeneration(
                id=request_id, source_id=source_id, request=payload, export_ids=[item.id for item in exports],
            ))
            return exports

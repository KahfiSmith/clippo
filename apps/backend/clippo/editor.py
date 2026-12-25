"""Revisioned clip documents shared by the editor and export pipeline."""

import hashlib
from io import BytesIO
from typing import Annotated, Literal

from fastapi import Request
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .captions import CaptionStyle
from .contracts import ClipView, EditInput
from .db import Clip, EditorRevision, LibraryAsset, Source, Transcript, new_id
from .library_fonts import get_font, library_path

Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Aspect = Literal["9:16", "16:9", "1:1", "4:5"]
TextBackground = Literal["full", "compact"]
ASPECTS = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (720, 720), "4:5": (720, 900)}
ASSET_LIMIT = 8 * 1024 * 1024


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["video", "text", "image"]
    x: float = Field(default=0, ge=0, le=1)
    y: float = Field(default=0, ge=0, le=1)
    w: float = Field(default=1, ge=.02, le=1)
    h: float = Field(default=1, ge=.02, le=1)
    fit: Literal["cover", "contain"] = "cover"
    zoom: float = Field(default=1, ge=1, le=3)
    anchor_x: float = Field(default=.5, ge=0, le=1)
    anchor_y: float = Field(default=.5, ge=0, le=1)
    text: str = Field(default="", max_length=400)
    color: Color = "#FFFFFF"
    size: int = Field(default=42, ge=12, le=160)
    background_opacity: int = Field(default=0, ge=0, le=100)
    background_style: TextBackground | None = None
    asset_id: str | None = None
    start_ms: int = Field(default=0, ge=0)
    end_ms: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def bounds(self):
        if self.x + self.w > 1.000001 or self.y + self.h > 1.000001:
            raise ValueError("The layer must fit inside the canvas.")
        if self.end_ms is not None and self.end_ms <= self.start_ms:
            raise ValueError("Layer end must follow its start.")
        if self.kind == "image" and not self.asset_id:
            raise ValueError("Image layers need an image asset.")
        return self


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    aspect: Aspect = "9:16"
    background: Color = "#000000"
    layers: list[Layer] = Field(min_length=1, max_length=12)
    captions: CaptionStyle | None = None

    @model_validator(mode="after")
    def valid_layers(self):
        videos = sum(layer.kind == "video" for layer in self.layers)
        if not 1 <= videos <= 3 or len({layer.id for layer in self.layers}) != len(self.layers):
            raise ValueError("Include one to three video regions and use unique layer IDs.")
        return self


class EditorInput(EditInput):
    document: Document


class EditorView(ClipView):
    document: Document
    proxy_id: str
    project_id: str
    source_id: str
    source_duration_ms: int
    persisted: bool


class LibraryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    kind: str


def default_document():
    return Document(layers=[Layer(id="video", kind="video")])


def snapshot(db, clip):
    return db.scalar(select(EditorRevision.document).where(
        EditorRevision.clip_id == clip.id, EditorRevision.revision <= clip.revision,
    ).order_by(EditorRevision.revision.desc()).limit(1))


def assets_for(db, document):
    ids = {layer.asset_id for layer in document.layers if layer.kind == "image"}
    assets = {}
    for id in ids:
        item = db.get(LibraryAsset, id)
        if item is None or item.kind != "images":
            raise ValueError("One or more image assets are unavailable.")
        assets[id] = item
    if document.captions and document.captions.font_id:
        id = document.captions.font_id
        font = get_font(db, id)
        if font is None:
            raise ValueError("The selected caption font is unavailable.")
        assets[id] = font
    return assets


def validate_document(db, clip, document, duration_ms):
    assets_for(db, document)
    if document.captions:
        transcript = db.get(Transcript, document.captions.transcript_id)
        if transcript is None or transcript.source_id != clip.source_id:
            raise ValueError("Select a caption transcript from the clip's source.")
    for layer in document.layers:
        if layer.kind == "video":
            continue
        if layer.start_ms >= duration_ms or layer.end_ms is not None and layer.end_ms > duration_ms:
            raise ValueError("Overlay time must be within the clip.")


def register(api, engine, settings):
    from .api import (ApiError, BINARY_UPLOAD, binary_upload_blocks, binary_upload_length,
                      check_revision, check_trim, ready_source_duration, required)

    def editor_view(db, clip):
        source = required(db, Source, clip.source_id)
        duration = ready_source_duration(source)
        data = snapshot(db, clip)
        if data is None:
            from .review import accepted_transcript
            preferred = accepted_transcript(db, clip.id)
            document = default_document()
            if preferred:
                document.captions = CaptionStyle(transcript_id=preferred)
        else:
            document = data
        return EditorView(
            **ClipView.model_validate(clip).model_dump(), document=document,
            source_id=source.id, project_id=source.project_id, proxy_id=source.proxy_id,
            source_duration_ms=duration, persisted=data is not None,
        )

    @api.get("/clips/{id}/document", response_model=EditorView)
    def view_editor(id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            return editor_view(db, required(db, Clip, id))

    @api.put("/clips/{id}/document", response_model=EditorView)
    def save_editor(id: str, values: EditorInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            clip = required(db, Clip, id)
            check_revision(clip, values.expected_revision)
            check_trim(required(db, Source, clip.source_id), values)
            try:
                validate_document(db, clip, values.document, values.end_ms - values.start_ms)
            except ValueError as exc:
                raise ApiError(422, "invalid_document", str(exc)) from exc
            clip.name, clip.start_ms, clip.end_ms = values.name, values.start_ms, values.end_ms
            clip.revision += 1
            db.add(EditorRevision(clip_id=id, revision=clip.revision, document=values.document.model_dump()))
            db.flush()
            return editor_view(db, clip)

    @api.post("/library/images", response_model=LibraryView, status_code=201, openapi_extra=BINARY_UPLOAD)
    async def upload_image(request: Request, filename: str = "Image"):
        from fastapi.concurrency import run_in_threadpool

        size = binary_upload_length(request, ASSET_LIMIT, "image", "8 MiB")
        payload = bytearray()
        async for block in binary_upload_blocks(request, size):
            payload.extend(block)
        return await run_in_threadpool(save_image, engine, settings, payload, filename)

    @api.get("/library/{id}/content", response_class=FileResponse)
    def library_asset(id: str):
        with Session(engine) as db:
            item = get_font(db, id) or required(db, LibraryAsset, id)
            path = library_path(settings, item)
            if not path.is_file():
                raise ApiError(404, "asset_missing", "This library item is missing from local storage.")
            return FileResponse(path, media_type="image/png" if item.kind == "images" else
                                ("font/otf" if item.suffix == ".otf" else "font/ttf"))


def save_library_file(engine, settings, content, kind, suffix, filename):
    id = new_id()
    settings.require_space(len(content))
    path = settings.media_path(kind, id, suffix)
    stage = settings.media_path("temp", id, suffix)
    saved = False
    try:
        stage.write_bytes(content)
        with Session(engine) as db, db.begin():
            db.add(LibraryAsset(id=id, kind=kind, suffix=suffix, name=filename[:120],
                                sha256=hashlib.sha256(content).hexdigest(), bytes=len(content)))
            stage.rename(path)
        saved = True
        return LibraryView(id=id, name=filename[:120], kind=kind)
    finally:
        stage.unlink(missing_ok=True)
        if not saved:
            path.unlink(missing_ok=True)


def save_image(engine, settings, payload, filename):
    from .api import ApiError

    try:
        with Image.open(BytesIO(payload), formats=("PNG", "JPEG", "WEBP")) as image:
            if max(image.size) > 4096 or image.width * image.height > 8_000_000:
                raise ValueError("Image dimensions exceed the limit.")
            out = BytesIO()
            image.convert("RGBA").save(out, format="PNG")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as exc:
        raise ApiError(422, "invalid_image", "Choose a PNG, JPEG, or WebP image up to 8 megapixels.") from exc
    return save_library_file(engine, settings, out.getvalue(), "images", ".png", filename)

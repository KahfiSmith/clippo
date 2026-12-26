"""Reusable editor styles, immutable template versions, and batch application."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .captions import CaptionStyle, Painter, project_words
from .contracts import Name
from .db import Clip, EditorRevision, Template, TemplateVersion, Transcript, Source
from .library_fonts import BUILTIN_FONTS, library_path
from .media import MediaError
from .editor_render import render
from .editor import Aspect, Color, Document, Layer, assets_for, default_document, snapshot, validate_document

VARIABLE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
ALLOWED = {"username", "channel_name", "clip_title", "episode"}
CAPTION_FIELDS = set(CaptionStyle.model_fields) - {"transcript_id", "overrides", "offset_ms"}


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=1, ge=1, le=1)
    aspect: Aspect
    background: Color = "#000000"
    layers: list[Layer] = Field(min_length=1, max_length=12)
    windows: dict[str, tuple[float, float]] = Field(default_factory=dict, max_length=12)
    caption_style: dict | None = None

    @model_validator(mode="after")
    def valid(self):
        Document(aspect=self.aspect, background=self.background, layers=self.layers)
        for layer in self.layers:
            if layer.start_ms or layer.end_ms is not None:
                raise ValueError("Template overlays use relative windows.")
            if any(name not in ALLOWED for name in VARIABLE.findall(layer.text)):
                raise ValueError("The template contains an unsupported variable.")
        overlay_ids = {layer.id for layer in self.layers if layer.kind != "video"}
        if any(id not in overlay_ids or not 0 <= start < end <= 1
               for id, (start, end) in self.windows.items()):
            raise ValueError("Invalid template overlay window.")
        if self.caption_style is not None:
            if set(self.caption_style) - CAPTION_FIELDS:
                raise ValueError("Template caption style cannot include transcript data.")
            CaptionStyle(transcript_id="template", **self.caption_style)
        return self


class TemplateInput(BaseModel):
    name: Name
    layout: Layout


class TemplateView(TemplateInput):
    id: str
    version: int
    builtin: bool = False


class SaveFromClip(BaseModel):
    name: Name
    clip_id: str


class UpdateTemplate(TemplateInput):
    expected_version: int = Field(ge=1)


class ClipTarget(BaseModel):
    clip_id: str
    expected_revision: int = Field(ge=1, strict=True)


class TemplateRequest(BaseModel):
    variables: dict[str, str] = Field(default_factory=dict, max_length=4)
    expected_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def valid_variables(self):
        if set(self.variables) - ALLOWED or any(len(value) > 100 for value in self.variables.values()):
            raise ValueError("Use supported template variables up to 100 characters.")
        return self


class PreviewInput(TemplateRequest):
    clip: ClipTarget
    time_ms: int | None = Field(default=None, ge=0)


class ApplyInput(TemplateRequest):
    clips: list[ClipTarget] = Field(min_length=1, max_length=50)


class Applied(BaseModel):
    clip_id: str
    revision: int
    aspect: Aspect
    caption_effect: str | None
    layers: int


def builtins():
    video = Layer(id="video", kind="video")
    top = video.model_copy(update={"h": .5})
    bottom = video.model_copy(update={"id": "video-2", "y": .5, "h": .5})
    variants = [
        ("podcast-bold", "Podcast Bold", [video], {"effect": "word-highlight", "size": 66}),
        ("minimal-clean", "Minimal Clean", [video], {"effect": "static", "size": 48}),
        ("viral-caption", "Viral Caption", [video], {"effect": "word-pop", "size": 64}),
        ("split-screen", "Split Screen", [top, bottom], {"effect": "highlight-box", "size": 50}),
    ]
    return {f"builtin-{slug}": TemplateView(
        id=f"builtin-{slug}", version=1, builtin=True, name=name,
        layout=Layout(aspect="9:16", layers=layers, caption_style=style),
    ) for slug, name, layers, style in variants}


def layout_from_clip(db, clip):
    document = Document.model_validate(snapshot(db, clip) or default_document())
    duration = clip.end_ms - clip.start_ms
    windows = {}
    for layer in document.layers:
        if layer.kind != "video" and (layer.start_ms or layer.end_ms is not None):
            left = min(1, layer.start_ms / duration)
            right = min(1, (layer.end_ms or duration) / duration)
            if left < right:
                windows[layer.id] = (left, right)
    return Layout(
        aspect=document.aspect, background=document.background,
        layers=[layer.model_copy(update={"start_ms": 0, "end_ms": None}) for layer in document.layers],
        windows=windows,
        caption_style=(document.captions.model_dump(include=CAPTION_FIELDS) if document.captions else None),
    )


def resolve(layout, previous, duration, variables):
    def replace(match):
        name = match[1]
        value = variables.get(name)
        if not value:
            raise ValueError(f"Provide a value for {name}.")
        return value

    layers = []
    for layer in layout.layers:
        data = layer.model_dump()
        data["text"] = VARIABLE.sub(replace, layer.text)
        if layer.id in layout.windows:
            left, right = layout.windows[layer.id]
            data.update(start_ms=min(duration - 1, round(duration * left)), end_ms=max(1, round(duration * right)))
            data["end_ms"] = max(data["end_ms"], data["start_ms"] + 1)
        layers.append(Layer.model_validate(data))
    captions = previous.captions
    if captions is not None and layout.caption_style is not None:
        captions = CaptionStyle.model_validate({**captions.model_dump(), **layout.caption_style})
    return Document(aspect=layout.aspect, background=layout.background, layers=layers, captions=captions)


def register(api, engine, settings):
    from .api import ApiError, BINARY_UPLOAD, binary_upload_blocks, binary_upload_length, check_revision, required
    from .template_bundle import BUNDLE_LIMIT, pack, publish_files, read_bundle
    from .review import accepted_transcript

    preset = builtins()

    def read(db, id):
        if id in preset:
            return preset[id]
        item = required(db, Template, id)
        if item.archived:
            raise ApiError(404, "not_found", "That template is archived.")
        version = db.get(TemplateVersion, (id, item.version))
        return TemplateView(id=id, name=version.name, version=item.version, layout=version.layout)

    def validate_layout(db, layout):
        document = Document(aspect=layout.aspect, layers=layout.layers)
        if layout.caption_style is not None:
            document.captions = CaptionStyle(transcript_id="template", **layout.caption_style)
        try:
            assets_for(db, document)
        except ValueError as exc:
            raise ApiError(422, "missing_template_asset", str(exc)) from exc

    def save(db, values, existing=None):
        validate_layout(db, values.layout)
        item = existing or Template(name=values.name)
        if existing is None:
            db.add(item)
            db.flush()
        else:
            item.name, item.version = values.name, item.version + 1
        db.add(TemplateVersion(template_id=item.id, version=item.version, name=values.name,
                               layout=values.layout.model_dump()))
        return TemplateView(id=item.id, name=item.name, version=item.version, layout=values.layout)

    @api.get("/templates", response_model=list[TemplateView])
    def list_templates():
        with Session(engine) as db:
            ids = db.scalars(select(Template.id).where(Template.archived.is_(False)).order_by(Template.name)).all()
            return [*preset.values(), *(read(db, id) for id in ids)]

    @api.get("/templates/{id}", response_model=TemplateView)
    def read_template(id: str):
        with Session(engine) as db:
            return read(db, id)

    @api.post("/templates", response_model=TemplateView, status_code=201)
    def create_template(values: TemplateInput):
        with Session(engine) as db, db.begin():
            return save(db, values)

    @api.post("/templates/from-clip", response_model=TemplateView, status_code=201)
    def save_from_clip(values: SaveFromClip):
        with Session(engine) as db, db.begin():
            clip = required(db, Clip, values.clip_id)
            return save(db, TemplateInput(name=values.name, layout=layout_from_clip(db, clip)))

    @api.put("/templates/{id}", response_model=TemplateView)
    def update_template(id: str, values: UpdateTemplate):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            item = required(db, Template, id)
            if item.archived or item.version != values.expected_version:
                raise ApiError(409, "template_conflict", "Reload the latest template revision.")
            return save(db, values, item)

    @api.delete("/templates/{id}", status_code=200)
    def archive_template(id: str):
        with Session(engine) as db, db.begin():
            required(db, Template, id).archived = True
            return {"archived": True}

    @api.get("/templates/{id}/bundle", response_class=Response)
    def export_bundle(id: str):
        with Session(engine) as db:
            item = read(db, id)
            doc = Document(aspect=item.layout.aspect, layers=item.layout.layers)
            if item.layout.caption_style is not None:
                doc.captions = CaptionStyle(transcript_id="template", **item.layout.caption_style)
            try:
                assets = assets_for(db, doc)
                data = pack(item, {id: asset for id, asset in assets.items() if id not in BUILTIN_FONTS}, settings)
            except ValueError as exc:
                raise ApiError(422, "template_bundle", str(exc)) from exc
            return Response(data, media_type="application/zip", headers={
                "Content-Disposition": 'attachment; filename="clippo-template.zip"'
            })

    def save_bundle(data):
        published = []
        committed = False
        try:
            manifest, files = read_bundle(data)
            values = TemplateInput.model_validate(manifest)
            with Session(engine) as db, db.begin():
                ids = publish_files(db, settings, files, published)
                for layer in values.layout.layers:
                    if layer.asset_id in ids:
                        layer.asset_id = ids[layer.asset_id]
                style = values.layout.caption_style
                if style and style.get("font_id") in ids:
                    style["font_id"] = ids[style["font_id"]]
                result = save(db, values)
            committed = True
            return result
        except ValueError as exc:
            raise ApiError(422, "template_bundle", str(exc)) from exc
        finally:
            if not committed:
                for path in published:
                    path.unlink(missing_ok=True)

    @api.post("/templates/bundle", response_model=TemplateView, status_code=201, openapi_extra=BINARY_UPLOAD)
    async def import_bundle(request: Request):
        length = binary_upload_length(request, BUNDLE_LIMIT, "template bundle", "32 MiB")
        data = bytearray()
        async for block in binary_upload_blocks(request, length):
            data.extend(block)
        return await run_in_threadpool(save_bundle, data)

    def selected_template(db, id, values):
        template = read(db, id)
        if values.expected_version is not None and values.expected_version != template.version:
            raise ApiError(409, "template_conflict", "Refresh the template before applying it.")
        validate_layout(db, template.layout)
        return template

    def target_document(db, target, template, variables):
        clip = required(db, Clip, target.clip_id)
        check_revision(clip, target.expected_revision)
        old = Document.model_validate(snapshot(db, clip) or default_document())
        if old.captions is None and template.layout.caption_style is not None:
            transcript = accepted_transcript(db, clip.id) or db.scalar(
                select(Transcript.id).where(Transcript.source_id == clip.source_id)
                .order_by(Transcript.version.desc()).limit(1)
            )
            if transcript:
                old.captions = CaptionStyle(transcript_id=transcript)
        duration = clip.end_ms - clip.start_ms
        try:
            document = resolve(template.layout, old, duration, {"clip_title": clip.name, **variables})
            validate_document(db, clip, document, duration)
        except ValueError as exc:
            raise ApiError(422, "invalid_template_application", str(exc)) from exc
        return clip, document

    @api.post("/templates/{id}/preview-frame", response_class=Response)
    def preview_frame(id: str, values: PreviewInput):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            template = selected_template(db, id, values)
            clip, document = target_document(db, values.clip, template, values.variables)
            source = required(db, Source, clip.source_id)
            if not source.proxy_id:
                raise ApiError(409, "source_not_ready", "Wait for the source preview.")
            proxy = settings.media_path("proxies", source.proxy_id)
            start, duration = clip.start_ms, clip.end_ms - clip.start_ms
            paths = {key: library_path(settings, item)
                     for key, item in assets_for(db, document).items()}
            style = document.captions
            words = project_words(db, style, source.id, clip.start_ms, clip.end_ms) if style else []
        if not proxy.is_file() or any(not path.is_file() for path in paths.values()):
            raise ApiError(404, "asset_missing", "A preview asset is missing.")
        at = min(duration - 1, values.time_ms if values.time_ms is not None else min(1200, duration // 2))
        track = None
        if style is not None:
            def track(directory, width, height):
                painter = Painter(words, style, width, height, paths.get(style.font_id))
                file = directory / "captions.png"
                painter.paint(painter.state(at)).save(file)
                return file
        try:
            with TemporaryDirectory(prefix="template-preview-", dir=settings.root / "temp") as folder:
                output = Path(folder) / "preview.png"
                render(proxy, output, lambda: None, start, duration, document, paths, track,
                       360, frame_ms=at)
                return Response(output.read_bytes(), media_type="image/png",
                                headers={"Cache-Control": "no-store"})
        except (MediaError, OSError) as exc:
            raise ApiError(422, "preview_unavailable", "The template preview could not be rendered.") from exc

    @api.post("/templates/{id}/apply", response_model=list[Applied])
    def apply_template(id: str, values: ApplyInput, preview: bool = False):
        if len({item.clip_id for item in values.clips}) != len(values.clips):
            raise ApiError(422, "duplicate_clip", "Select each clip once.")
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE" if not preview else "BEGIN"))
            template = selected_template(db, id, values)
            result = []
            for target in values.clips:
                clip, document = target_document(db, target, template, values.variables)
                if not preview:
                    clip.revision += 1
                    db.add(EditorRevision(clip_id=clip.id, revision=clip.revision, document=document.model_dump()))
                result.append(Applied(clip_id=clip.id, revision=clip.revision, aspect=document.aspect,
                                      caption_effect=document.captions.effect if document.captions else None,
                                      layers=len(document.layers)))
            return result

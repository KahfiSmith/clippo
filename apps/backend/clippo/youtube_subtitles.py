"""Edit and re-export the timed captions retained for a YouTube clip."""

from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .captions import CaptionOffsetMs, Word, WordEdit, WordKey
from .contracts import ExportView
from .db import Asset, Clip, EditorRevision, Export, Job, Source, YouTubeClipMedia
from .project_admin import live_project
from .transcripts import JsonSegment, JsonWord, ParsedTranscript


class YouTubeSubtitles(BaseModel):
    revision: int
    duration_ms: int
    cues: list[JsonSegment]
    edits: dict[WordKey, WordEdit]
    offset_ms: CaptionOffsetMs = 0


class SubtitleCorrection(BaseModel):
    expected_revision: int = Field(ge=1, strict=True)
    edits: dict[WordKey, WordEdit] = Field(max_length=1000)
    offset_ms: CaptionOffsetMs | None = None


def timed_words(cues: list[dict], edits: dict, duration_ms: int, offset_ms: int) -> list[Word]:
    words = []
    for cue_index, cue in enumerate(cues):
        for word_index, original in enumerate(cue["words"]):
            edit = edits.get(f"{cue_index}.{word_index}")
            if edit is None:
                words.append(Word(original["text"], original["start_ms"], original["end_ms"]))
                continue
            if edit["hidden"]:
                continue
            start, end = edit["start_ms"], edit["end_ms"]
            tokens = [edit["text"].strip()] if edit["joined"] else edit["text"].split()
            for index, token in enumerate(tokens):
                words.append(Word(token, start + (end - start) * index // len(tokens),
                                  start + (end - start) * (index + 1) // len(tokens)))
    shifted = []
    for word in words:
        start, end = max(0, word.start + offset_ms), min(duration_ms, word.end + offset_ms)
        if start < end:
            shifted.append(Word(word.text, start, end))
    return sorted(shifted, key=lambda word: (word.start, word.end))


def export_subtitle_offset(config: dict) -> int:
    return (config.get("captions") or {}).get("offset_ms", 0)


def caption_cues(parsed: ParsedTranscript) -> list[dict]:
    return [JsonSegment(
        start_ms=cue.start_ms, end_ms=cue.end_ms,
        words=[JsonWord(text=word.text, start_ms=word.start_ms, end_ms=word.end_ms) for word in cue.words],
    ).model_dump(exclude_none=True) for cue in parsed.segments]


def register(api, engine, settings):
    from .api import ApiError, check_revision, export_view, required

    def editable(db, export_id):
        item = required(db, Export, export_id)
        clip = required(db, Clip, item.clip_id)
        source = required(db, Source, clip.source_id)
        live_project(db, source.project_id)
        job = required(db, Job, item.job_id)
        media = db.get(YouTubeClipMedia, clip.id)
        if job.kind != "youtube_clip" or not item.asset_id or media is None:
            raise ApiError(409, "subtitles_unavailable", "Generate a YouTube clip with automatic subtitles to edit its words.")
        return item, clip, job, media

    @api.get("/exports/{export_id}/subtitles", response_model=YouTubeSubtitles)
    def read_subtitles(export_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            _, clip, job, media = editable(db, export_id)
            return YouTubeSubtitles(
                revision=clip.revision, duration_ms=media.duration_ms, cues=media.cues,
                edits=job.config.get("subtitle_edits", {}), offset_ms=export_subtitle_offset(job.config),
            )

    @api.post("/exports/{export_id}/subtitles", response_model=ExportView, status_code=202)
    def render_subtitle_correction(export_id: str, values: SubtitleCorrection):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            item, clip, job, media = editable(db, export_id)
            asset = required(db, Asset, media.asset_id)
            if not settings.media_path(asset.kind, asset.id).is_file():
                raise ApiError(409, "segment_missing", "The saved YouTube segment is missing. Generate the clip again.")
            valid_keys = {f"{index}.{word_index}" for index, cue in enumerate(media.cues)
                          for word_index in range(len(cue["words"]))}
            for key, edit in values.edits.items():
                if key not in valid_keys or edit.end_ms > media.duration_ms or not edit.text.strip() or "\x00" in edit.text:
                    raise ApiError(422, "invalid_subtitle_edit", "Enter caption text and timing within the selected clip.")
                try:
                    edit.text.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise ApiError(422, "invalid_subtitle_edit", "The caption contains an invalid text character.") from exc

            edits = values.model_dump(mode="json")["edits"]
            original_offset = export_subtitle_offset(job.config)
            offset_ms = original_offset if values.offset_ms is None else values.offset_ms
            if edits == job.config.get("subtitle_edits", {}) and offset_ms == original_offset:
                return export_view(db, item)
            if clip.revision == values.expected_revision + 1:
                previous = db.scalar(select(Export).join(Job).where(
                    Export.clip_id == clip.id, Export.revision == clip.revision, Job.kind == "youtube_clip",
                ))
                if previous is not None:
                    previous_config = required(db, Job, previous.job_id).config
                    if (previous_config.get("subtitle_parent_id") == item.id
                            and previous_config.get("subtitle_edits") == edits
                            and export_subtitle_offset(previous_config) == offset_ms):
                        return export_view(db, previous)
            check_revision(clip, values.expected_revision)

            clip.revision += 1
            db.add(EditorRevision(clip_id=clip.id, revision=clip.revision, document=item.document))
            correction = Job(source_id=clip.source_id, kind="youtube_clip", config={
                **job.config, "subtitle_parent_id": item.id, "subtitle_edits": edits,
                "captions": {**job.config["captions"], "offset_ms": offset_ms},
            })
            db.add(correction)
            db.flush()
            revised = Export(
                clip_id=clip.id, job_id=correction.id, name=item.name, revision=clip.revision,
                start_ms=item.start_ms, end_ms=item.end_ms, document=item.document, resolution=item.resolution,
            )
            db.add(revised)
            db.flush()
            return export_view(db, revised)

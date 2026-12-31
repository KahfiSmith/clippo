"""Shared raster captions for editor preview and frame-accurate exports."""

from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Query, Request, Response
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Clip, LibraryAsset, Transcript, TranscriptSegment, TranscriptWord
from .library_fonts import BUILTIN_FONTS, get_font, library_path, local_fonts

HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
WordKey = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,5}\.[0-9]{1,5}$")]
CaptionOffsetMs = Annotated[int, Field(ge=-60_000, le=60_000)]
Effect = Literal[
    "static", "word-highlight", "word-pop", "word-reveal", "highlight-box", "animotion", "typewriter",
    "single-word-pop",
]
SINGLE_WORD_POP_SCALE = 22
SINGLE_WORD_POP_MS = 220


class WordEdit(BaseModel):
    text: str = Field(min_length=1, max_length=160)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    hidden: bool = False
    joined: bool = False

    @model_validator(mode="after")
    def valid_time(self):
        if self.start_ms >= self.end_ms or len(self.text.split()) > self.end_ms - self.start_ms:
            raise ValueError("The word needs a positive interval for each token.")
        return self


class CaptionStyle(BaseModel):
    transcript_id: str
    font_id: str | None = None
    effect: Effect = "word-highlight"
    fill: HexColor = "#FFFFFF"
    active: HexColor = "#F9DE68"
    stroke: HexColor = "#101116"
    stroke_width: int | None = Field(default=None, ge=0, le=12)
    size: int = Field(default=56, ge=16, le=144)
    background_opacity: int = Field(default=0, ge=0, le=100)
    y: float = Field(default=.78, ge=.12, le=.88)
    max_words: int = Field(default=5, ge=2, le=8)
    offset_ms: CaptionOffsetMs = 0
    overrides: dict[WordKey, WordEdit] = Field(default_factory=dict, max_length=1000)


@dataclass(frozen=True)
class Word:
    text: str
    start: int
    end: int


def project_words(db, style, source_id, start, end):
    transcript = db.get(Transcript, style.transcript_id)
    if transcript is None or transcript.source_id != source_id:
        raise ValueError("The caption transcript must belong to this clip's source.")
    rows = db.execute(
        select(TranscriptSegment.ordinal, TranscriptWord.ordinal, TranscriptWord.text,
               TranscriptWord.start_ms, TranscriptWord.end_ms)
        .join(TranscriptWord, TranscriptWord.segment_id == TranscriptSegment.id)
        .where(TranscriptSegment.transcript_id == style.transcript_id)
        .order_by(TranscriptSegment.ordinal, TranscriptWord.ordinal)
    )
    words = []
    for segment, ordinal, text, left, right in rows:
        edit = style.overrides.get(f"{segment}.{ordinal}")
        if edit:
            if edit.hidden:
                continue
            text, left, right = edit.text, edit.start_ms, edit.end_ms
        left += style.offset_ms
        right += style.offset_ms
        pieces = [text.strip()] if edit and edit.joined and text.strip() else text.split()
        for index, piece in enumerate(pieces):
            begin = max(0, left + (right - left) * index // len(pieces) - start)
            stop = min(end - start, left + (right - left) * (index + 1) // len(pieces) - start)
            if begin < stop:
                words.append(Word(piece, begin, stop))
    return sorted(words, key=lambda word: (word.start, word.end))


class Painter:
    def __init__(self, words, style, width, height, font_path=None):
        self.style, self.width, self.height = style, width, height
        self.font_path = font_path
        self.size = max(12, round(style.size * width / 720))
        self.font = self.font_at(self.size)
        self.gap = max(7, self.size // 4)
        self.groups = []
        group = []
        for word in words:
            if group and (
                style.effect == "single-word-pop" or len(group) >= style.max_words
                or word.start - group[-1].end > 500
                or group[-1].text.endswith((".", "?", "!"))
                or sum(self.font.getlength(item.text) + self.gap for item in [*group, word]) > width * .86
            ):
                self.groups.append(tuple(group))
                group = []
            group.append(word)
        if group:
            self.groups.append(tuple(group))
        self.starts = [group[0].start for group in self.groups]
        self.ends = [max(word.end for word in group) for group in self.groups]
        if style.effect == "animotion":
            for index, end in enumerate(self.ends):
                following = self.starts[index + 1] if index + 1 < len(self.starts) else end + 180
                self.ends[index] = following if following - end < 450 else end + 180

    @lru_cache(maxsize=128)
    def font_at(self, size):
        return ImageFont.truetype(str(self.font_path), size) if self.font_path else ImageFont.load_default(size)

    def state(self, ms):
        index = bisect_right(self.starts, ms) - 1
        if index < 0:
            return (-1, -1, 0)
        group = self.groups[index]
        if ms >= self.ends[index]:
            return (-1, -1, 0)
        active = next((i for i, word in enumerate(group) if word.start <= ms < word.end), -1)
        effect = self.style.effect
        if effect == "word-reveal":
            active = sum(word.start <= ms for word in group) - 1
        scale = 0
        if effect == "typewriter":
            active = sum(word.start <= ms for word in group) - 1
            if active >= 0:
                word = group[active]
                if ms >= word.end:
                    scale = len(word.text)
                else:
                    span = max(1, word.end - word.start)
                    ratio = (ms - word.start) / span
                    scale = max(1, min(len(word.text), int(ratio * len(word.text)) + 1))
        elif effect == "animotion":
            active = next((i for i in range(len(group) - 1, -1, -1)
                           if group[i].start <= ms < group[i].end + 60), -1)
            scale = 10 if active >= 0 else 0
        elif effect in ("word-pop", "single-word-pop") and active >= 0:
            word = group[active]
            pop_ms, peak_scale = (SINGLE_WORD_POP_MS, SINGLE_WORD_POP_SCALE) if effect == "single-word-pop" else (160, 15)
            phase = min(1, (ms - word.start) / min(pop_ms, word.end - word.start))
            scale = round(peak_scale * (1 - abs(2 * phase - 1)))
        return index, active if effect != "static" else -1, scale

    def paint(self, state):
        image = Image.new("RGBA", (self.width, self.height))
        index, active, scale = state
        if index < 0:
            return image
        group = self.groups[index]
        font = self.font
        effect = self.style.effect
        lengths = [font.getlength(word.text) for word in group]
        total = sum(lengths) + (len(group) - 1) * self.gap
        if effect == "animotion":
            # Reserve space for the largest word's pop so the line stays centered.
            total += max(lengths) * .10
        elif effect == "single-word-pop":
            total *= 1 + SINGLE_WORD_POP_SCALE / 100
        if total > self.width * .9:
            font = self.font_at(max(7, round(self.size * self.width * .88 / total)))
            lengths = [font.getlength(word.text) for word in group]
        total = sum(lengths) + (len(group) - 1) * self.gap
        x, y = (self.width - total) / 2, round(self.height * self.style.y)
        draw = ImageDraw.Draw(image)
        if self.style.background_opacity:
            alpha = round(self.style.background_opacity * 255 / 100)
            padding = round(font.size * .8)
            draw.rectangle((0, y - padding, self.width - 1, y + padding), fill=(0, 0, 0, alpha))
        stroke_width = self.style.stroke_width
        if stroke_width is None:
            stroke_width = max(1, font.size // 19)
        else:
            stroke_width = round(stroke_width * self.width / 720)
        for i, (word, length) in enumerate(zip(group, lengths)):
            word_left = x
            center = x + length / 2
            x += length + self.gap
            if effect in ("word-reveal", "typewriter") and i > active:
                continue
            chosen = i == active
            if effect == "typewriter" and chosen:
                partial = word.text[:max(0, scale)]
                if not partial:
                    continue
                draw.text((word_left, y), partial, font=font, anchor="lm", fill=self.style.active,
                          stroke_width=stroke_width, stroke_fill=self.style.stroke)
                continue
            color = self.style.active if chosen and effect in ("word-highlight", "animotion") else self.style.fill
            active_font = (self.font_at(max(7, round(font.size * (100 + scale) / 100)))
                           if chosen and scale and effect in ("word-pop", "animotion", "single-word-pop") else font)
            if chosen and effect == "highlight-box":
                box = draw.textbbox((center, y), word.text, font=font, anchor="mm")
                draw.rounded_rectangle((box[0] - 7, box[1] - 5, box[2] + 7, box[3] + 5),
                                       radius=6, fill=self.style.active)
            if effect == "animotion" and stroke_width:
                dx, dy = round(font.size * .07), round(font.size * .11)
                draw.text((center + dx, y + dy), word.text, font=active_font, anchor="mm",
                          fill=self.style.stroke, stroke_width=stroke_width, stroke_fill=self.style.stroke)
            position = (center, y)
            anchor = "mm"
            if effect == "single-word-pop":
                # Center each word's visible bounds, even as its size changes.
                left, top, right, bottom = draw.textbbox((0, 0), word.text, font=active_font, stroke_width=stroke_width)
                position = (self.width / 2 - (left + right) / 2, y - (top + bottom) / 2)
                anchor = None
            draw.text(position, word.text, font=active_font, anchor=anchor, fill=color,
                      stroke_width=stroke_width, stroke_fill=self.style.stroke)
        return image


def atlas(painter, seconds_ms, directory: Path, heartbeat):
    file = directory / "captions.ffconcat"
    states = {}
    spans = []
    stop = (seconds_ms * 30 + 999) // 1000
    for frame in range(stop):
        if frame % 30 == 0:
            heartbeat()
        state = painter.state(frame * 1000 // 30)
        if state not in states:
            name = f"caption-{len(states)}.png"
            painter.paint(state).save(directory / name, compress_level=1)
            states[state] = name
        name = states[state]
        if spans and spans[-1][0] == name:
            spans[-1] = (name, spans[-1][1] + 1)
        else:
            spans.append((name, 1))
    with file.open("w") as output:
        output.write("ffconcat version 1.0\n")
        for name, frames in spans:
            output.write(f"file '{name}'\noption framerate 30\nduration {frames / 30:.9f}\n")
        output.write(f"file '{spans[-1][0]}'\noption framerate 30\n")
    return file


def register(api, engine, settings):
    from fastapi.concurrency import run_in_threadpool

    from .api import ApiError, BINARY_UPLOAD, binary_upload_blocks, binary_upload_length, required
    from .editor import ASPECTS, ASSET_LIMIT, Document, LibraryView, save_library_file, snapshot

    @api.get("/library/fonts", response_model=list[LibraryView])
    def list_fonts():
        with Session(engine) as db:
            rows = db.scalars(select(LibraryAsset).filter_by(kind="fonts").order_by(LibraryAsset.name))
            bundled = [LibraryView(id=id, name=spec[0], kind="fonts") for id, spec in BUILTIN_FONTS.items()]
            dropped = [LibraryView(id=id, name=spec[0], kind="fonts") for id, spec in local_fonts().items()]
            return [*bundled, *dropped, *(LibraryView.model_validate(item) for item in rows)]

    def save_font(data, name):
        if bytes(data[:4]) not in (b"OTTO", b"\x00\x01\x00\x00"):
            raise ApiError(422, "invalid_font", "Choose an OpenType or TrueType font file.")
        try:
            ImageFont.truetype(BytesIO(data), 24).getbbox("Clippo 123")
        except (OSError, ValueError) as exc:
            raise ApiError(422, "invalid_font", "The font could not be read.") from exc
        return save_library_file(engine, settings, data, "fonts", ".otf" if data[:4] == b"OTTO" else ".ttf", name)

    @api.post("/library/fonts", response_model=LibraryView, status_code=201, openapi_extra=BINARY_UPLOAD)
    async def upload_font(request: Request, filename: str = "Font"):
        length = binary_upload_length(request, ASSET_LIMIT, "font", "8 MiB")
        data = bytearray()
        async for block in binary_upload_blocks(request, length):
            data.extend(block)
        return await run_in_threadpool(save_font, data, filename)

    @lru_cache(maxsize=8)
    def painter_for(id, revision):
        with Session(engine) as db:
            clip = required(db, Clip, id)
            if clip.revision != revision:
                raise ApiError(409, "revision_conflict", "Load the current editor revision for preview.")
            data = snapshot(db, clip)
            if data is None:
                raise ApiError(404, "captions_missing", "This clip has no saved caption track.")
            doc = Document.model_validate(data)
            style = doc.captions
            if style is None:
                raise ApiError(404, "captions_missing", "This clip has no caption track.")
            words = project_words(db, style, clip.source_id, clip.start_ms, clip.end_ms)
            font = get_font(db, style.font_id) if style.font_id else None
        path = library_path(settings, font) if font else None
        if style.font_id and (path is None or not path.is_file()):
            raise ApiError(404, "asset_missing", "The selected caption font is missing.")
        return Painter(words, style, *ASPECTS[doc.aspect], path)

    @api.get("/clips/{id}/caption-file", response_class=Response)
    def caption_file(id: str, format: Literal["srt", "vtt"] = "srt"):
        with Session(engine) as db:
            revision = required(db, Clip, id).revision
        painter = painter_for(id, revision)

        def stamp(value):
            hours, rem = divmod(value, 3_600_000)
            minutes, rem = divmod(rem, 60_000)
            seconds, ms = divmod(rem, 1000)
            separator = "," if format == "srt" else "."
            return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{ms:03}"

        lines = ["WEBVTT", ""] if format == "vtt" else []
        for index, group in enumerate(painter.groups, 1):
            if format == "srt":
                lines.append(str(index))
            lines.extend([f"{stamp(group[0].start)} --> {stamp(max(word.end for word in group))}",
                          " ".join(word.text for word in group), ""])
        return Response("\n".join(lines) + "\n", media_type="text/vtt" if format == "vtt" else "text/plain",
                        headers={"Content-Disposition": f'attachment; filename="clippo-captions.{format}"'})

    @api.get("/clips/{id}/caption-frame", response_class=Response)
    def caption_frame(id: str, revision: int, frame: Annotated[int, Query(ge=0, le=432_000)]):
        painter = painter_for(id, revision)
        output = BytesIO()
        painter.paint(painter.state(frame * 1000 // 30)).save(output, format="PNG", compress_level=1)
        return Response(output.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

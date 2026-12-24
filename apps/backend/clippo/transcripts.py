"""Normalize a bounded caption upload into immutable, source-timed records."""

import json
import re
from dataclasses import dataclass
from html import unescape
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

MAX_TRANSCRIPT_BYTES = 2 * 1024 * 1024
MAX_SEGMENTS = 10_000
MAX_WORDS = 50_000
PARSER_VERSION = 1
TranscriptFormat = Literal["srt", "vtt", "json"]
WordQuality = Literal["provided", "estimated"]

SRT_TIME = re.compile(r"([0-9]{2,4}):([0-5][0-9]):([0-5][0-9]),([0-9]{3})")
VTT_TIME = re.compile(r"(?:([0-9]{2,4}):)?([0-5][0-9]):([0-5][0-9])\.([0-9]{3})")
INLINE_TIME = re.compile(r"<([0-9][0-9.:]{0,20}:[0-9.:]{0,20})>")
SRT_MARKUP = re.compile(r"</?(?:b|i|u|s|font)(?:[ \t][^<>]*)?>", re.IGNORECASE)
VTT_MARKUP = re.compile(r"</?(?:b|i|u|c|v|lang|ruby)(?:\.[\w.-]+)?(?:[ \t][^<>]*)?>")
RUBY_ANNOTATION = re.compile(r"<rt(?:\.[\w.-]+)?>[^<]*</rt>")
BLOCKS = re.compile(r"\n(?:[ \t]*\n)+")


class TranscriptError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    start_ms: int
    end_ms: int
    quality: WordQuality


@dataclass(frozen=True, slots=True)
class Segment:
    text: str
    start_ms: int
    end_ms: int
    words: tuple[Word, ...]


@dataclass(frozen=True, slots=True)
class ParsedTranscript:
    segments: tuple[Segment, ...]
    word_count: int
    estimated_word_count: int
    has_overlaps: bool


class JsonWord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    start_ms: StrictInt
    end_ms: StrictInt


class JsonSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_ms: StrictInt
    end_ms: StrictInt
    text: str | None = None
    words: list[JsonWord] = Field(min_length=1, max_length=MAX_WORDS)


class JsonTranscript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: StrictInt
    segments: list[JsonSegment] = Field(min_length=1, max_length=MAX_SEGMENTS)


def timestamp_ms(value: str, format_: TranscriptFormat) -> int:
    pattern = SRT_TIME if format_ == "srt" else VTT_TIME
    match = pattern.fullmatch(value)
    if not match:
        raise TranscriptError("Invalid timestamp.")
    hours, minutes, seconds, milliseconds = (int(part or 0) for part in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + milliseconds


def estimate(tokens: list[str], start: int, end: int) -> list[Word]:
    if len(tokens) > MAX_WORDS:
        raise TranscriptError("Use up to 50,000 words per transcript.")
    available = end - start - len(tokens)
    if available < 0:
        raise TranscriptError("The timing span is too short for its words.")
    lengths = sum(map(len, tokens))
    current = start
    cumulative = 0
    words = []
    for index, token in enumerate(tokens, 1):
        cumulative += len(token)
        boundary = start + index + available * cumulative // lengths
        words.append(Word(token, current, boundary, "estimated"))
        current = boundary
    return words


def text_words(raw: str, start: int, end: int, format_: TranscriptFormat) -> tuple[str, tuple[Word, ...]]:
    if format_ == "srt":
        display = unescape(SRT_MARKUP.sub("", raw)).strip()
        return display, tuple(estimate(display.split(), start, end))

    markup_free = VTT_MARKUP.sub("", RUBY_ANNOTATION.sub("", raw))
    parts = INLINE_TIME.split(markup_free)
    anchors = [start, *(timestamp_ms(value, "vtt") for value in parts[1::2]), end]
    if any(right <= left for left, right in zip(anchors, anchors[1:])):
        raise TranscriptError("Inline timestamps must increase strictly inside the cue.")
    pieces = [unescape(piece) for piece in parts[::2]]
    display = "".join(pieces).strip()

    # An inline marker can split a display token (for example at a syllable).
    # Merge that span and estimate its words using the surrounding boundaries.
    boundaries = [0]
    for index, (previous, current) in enumerate(zip(pieces, pieces[1:]), 1):
        if not previous or not current or previous[-1].isspace() or current[0].isspace():
            boundaries.append(index)
    boundaries.append(len(pieces))

    words = []
    for first, last in zip(boundaries, boundaries[1:]):
        tokens = "".join(pieces[first:last]).split()
        left, right = anchors[first], anchors[last]
        if len(words) + len(tokens) > MAX_WORDS:
            raise TranscriptError("Use up to 50,000 words per transcript.")
        if len(anchors) > 2 and len(tokens) == 1 and last - first == 1:
            words.append(Word(tokens[0], left, right, "provided"))
        else:
            words.extend(estimate(tokens, left, right))
    return display, tuple(words)


def parse_caption_blocks(content: str, format_: TranscriptFormat):
    blocks = iter(BLOCKS.split(content.strip("\n")))
    if format_ == "vtt":
        header = next(blocks, "")
        first = header.split("\n", 1)[0]
        if not re.fullmatch(r"WEBVTT(?:[ \t]+.*)?", first) or "-->" in header:
            raise TranscriptError("The file must begin with a WEBVTT header.")
    ordinal = 0
    for block in blocks:
        lines = block.splitlines()
        if not lines:
            continue
        first = lines[0].strip()
        if format_ == "vtt" and (
            first == "NOTE" or first.startswith(("NOTE ", "NOTE\t")) or first in {"STYLE", "REGION"}
        ):
            continue
        ordinal += 1
        try:
            if "-->" not in lines[0]:
                if format_ == "srt" and not re.fullmatch(r"[0-9]+", first):
                    raise TranscriptError("Expected a cue number or timestamp.")
                lines = lines[1:]
            fields = lines[0].split() if lines else []
            if len(fields) < 3 or fields[1] != "-->" or (format_ == "srt" and len(fields) != 3):
                raise TranscriptError("Expected a cue start and end timestamp.")
            start, end = timestamp_ms(fields[0], format_), timestamp_ms(fields[2], format_)
            if start >= end:
                raise TranscriptError("The cue must end after it starts.")
            visible, words = text_words("\n".join(lines[1:]), start, end, format_)
            yield Segment(visible, start, end, words)
        except TranscriptError as exc:
            raise TranscriptError(f"Cue {ordinal}: {exc}") from exc


def parse_json(content: str):
    try:
        raw = json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise TranscriptError("Invalid Clippo JSON.") from exc
    if not isinstance(raw, dict) or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise TranscriptError("Use Clippo JSON with schema_version 1.")
    try:
        item = JsonTranscript.model_validate(raw)
    except ValidationError as exc:
        raise TranscriptError("Clippo JSON requires segments and words with text and integer times.") from exc
    for segment in item.segments:
        words = tuple(Word(word.text, word.start_ms, word.end_ms, "provided") for word in segment.words)
        visible = segment.text if segment.text is not None else " ".join(word.text for word in words)
        yield Segment(visible, segment.start_ms, segment.end_ms, words)


def validate_segment(segment: Segment, duration_ms: int) -> None:
    if not 0 <= segment.start_ms < segment.end_ms <= duration_ms:
        raise TranscriptError("The cue must fit within the source duration.")
    if not segment.text.strip() or not segment.words:
        raise TranscriptError("The cue must contain text and words.")
    previous_end = segment.start_ms
    for word in segment.words:
        if not word.text.strip() or not previous_end <= word.start_ms < word.end_ms <= segment.end_ms:
            raise TranscriptError("Words must contain text and have ordered, non-overlapping times inside the cue.")
        previous_end = word.end_ms
    try:
        if "\x00" in segment.text or any("\x00" in word.text for word in segment.words):
            raise TranscriptError("The cue contains an invalid text character.")
        segment.text.encode()
        for word in segment.words:
            word.text.encode()
    except UnicodeEncodeError as exc:
        raise TranscriptError("The cue contains an invalid Unicode character.") from exc


def parse_transcript(data: bytes | bytearray, format_: TranscriptFormat, duration_ms: int) -> ParsedTranscript:
    if not data or len(data) > MAX_TRANSCRIPT_BYTES:
        raise TranscriptError("Choose a non-empty transcript no larger than 2 MiB.")
    try:
        content = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise TranscriptError("Save the transcript as UTF-8 and try again.") from exc

    incoming = parse_json(content) if format_ == "json" else parse_caption_blocks(content, format_)
    segments = []
    word_count = estimated_word_count = 0
    for ordinal, segment in enumerate(incoming, 1):
        word_count += len(segment.words)
        if ordinal > MAX_SEGMENTS or word_count > MAX_WORDS:
            raise TranscriptError("Use up to 10,000 cues and 50,000 words per transcript.")
        try:
            validate_segment(segment, duration_ms)
        except TranscriptError as exc:
            raise TranscriptError(f"Cue {ordinal}: {exc}") from exc
        estimated_word_count += sum(word.quality == "estimated" for word in segment.words)
        segments.append(segment)
    if not segments:
        raise TranscriptError("The transcript has no caption cues.")

    segments.sort(key=lambda cue: (cue.start_ms, cue.end_ms))
    has_overlaps = False
    latest_end = 0
    for segment in segments:
        has_overlaps |= segment.start_ms < latest_end
        latest_end = max(latest_end, segment.end_ms)
    return ParsedTranscript(tuple(segments), word_count, estimated_word_count, has_overlaps)

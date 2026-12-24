"""Persist immutable transcript versions and read their ordered cues."""

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from .db import Transcript, TranscriptSegment, TranscriptWord, new_id
from .transcripts import PARSER_VERSION, ParsedTranscript, TranscriptFormat


def save_version(
    db: Session, source_id: str, name: str, format_: TranscriptFormat, digest: str,
    language: str, parsed: ParsedTranscript,
) -> tuple[Transcript, bool]:
    """Create a version or reuse an identical import inside the caller's write transaction."""
    existing = db.scalar(select(Transcript).filter_by(
        source_id=source_id, format=format_, sha256=digest,
        parser_version=PARSER_VERSION, language=language,
    ))
    if existing is not None:
        return existing, False

    previous = db.scalar(
        select(Transcript.version).where(Transcript.source_id == source_id)
        .order_by(Transcript.version.desc()).limit(1)
    )
    transcript = Transcript(
        source_id=source_id, version=(previous or 0) + 1, name=name, format=format_,
        sha256=digest, parser_version=PARSER_VERSION, language=language,
        segment_count=len(parsed.segments), word_count=parsed.word_count,
        estimated_word_count=parsed.estimated_word_count, has_overlaps=parsed.has_overlaps,
    )
    db.add(transcript)
    db.flush()

    segments, words = [], []
    for ordinal, cue in enumerate(parsed.segments):
        segment_id = new_id()
        segments.append({
            "id": segment_id, "transcript_id": transcript.id, "ordinal": ordinal,
            "text": cue.text, "start_ms": cue.start_ms, "end_ms": cue.end_ms,
            "word_count": len(cue.words),
            "estimated_word_count": sum(word.quality == "estimated" for word in cue.words),
        })
        words.extend({
            "segment_id": segment_id, "ordinal": index, "text": word.text,
            "start_ms": word.start_ms, "end_ms": word.end_ms, "quality": word.quality,
        } for index, word in enumerate(cue.words))

    db.execute(insert(TranscriptSegment), segments)
    db.execute(insert(TranscriptWord), words)
    return transcript, True

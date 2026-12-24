"""Turn a ranked candidate into a saved clip or mark it rejected."""

from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .analysis import CandidateView
from .contracts import TrimInput
from .db import Analysis, Candidate, Clip, Source, YouTubeSource


class ReviewInput(BaseModel):
    action: Literal["accept", "reject", "reset"]


def register(api, engine):
    from .api import ApiError, check_trim, required

    @api.patch("/candidates/{id}", response_model=CandidateView)
    def review_candidate(id: str, values: ReviewInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            item = required(db, Candidate, id)
            if values.action == "accept":
                if not item.clip_id:
                    run = required(db, Analysis, item.analysis_id)
                    source = required(db, Source, run.source_id)
                    if not source.proxy_id and db.get(YouTubeSource, source.id):
                        raise ApiError(409, "source_not_ready", "Attach a matching video before accepting a clip.")
                    trim = TrimInput(name=f"Suggested clip {item.rank}", start_ms=item.start_ms, end_ms=item.end_ms)
                    check_trim(source, trim)
                    clip = Clip(source_id=source.id, **trim.model_dump())
                    db.add(clip)
                    db.flush()
                    item.clip_id = clip.id
                item.state = "accepted"
            elif item.clip_id:
                raise ApiError(409, "clip_exists", "This candidate already has a saved clip.")
            else:
                item.state = "rejected" if values.action == "reject" else "pending"
            return CandidateView.model_validate(item)


def accepted_transcript(db, clip_id):
    return db.scalar(select(Analysis.transcript_id).join(Candidate).where(Candidate.clip_id == clip_id))

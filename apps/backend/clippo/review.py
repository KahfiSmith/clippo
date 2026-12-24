"""Turn a ranked candidate into a saved clip or mark it rejected."""

from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .analysis import CandidateView
from .db import Analysis, Candidate, Clip


class ReviewInput(BaseModel):
    action: Literal["accept", "reject", "reset"]


def register(api, engine):
    from .api import ApiError, required

    @api.patch("/candidates/{id}", response_model=CandidateView)
    def review_candidate(id: str, values: ReviewInput):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            item = required(db, Candidate, id)
            if values.action == "accept":
                if not item.clip_id:
                    run = required(db, Analysis, item.analysis_id)
                    clip = Clip(source_id=run.source_id, name=f"Suggested clip {item.rank}",
                                start_ms=item.start_ms, end_ms=item.end_ms)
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

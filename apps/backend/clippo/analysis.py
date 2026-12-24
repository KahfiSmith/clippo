"""Analysis queue handler and local API."""

from time import monotonic

from fastapi import APIRouter, Header
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .contracts import JobView
from .db import Analysis, Candidate, Job, Source, Transcript, TranscriptSegment, TranscriptWord
from .ranking import VERSION, Cue, Token, rank
from .youtube_projects import transcript_duration


class RankingConfig(BaseModel):
    min_ms: int = Field(default=30_000, ge=15_000, le=180_000, strict=True)
    max_ms: int = Field(default=60_000, ge=15_000, le=180_000, strict=True)
    threshold: int = Field(default=60, ge=0, le=100, strict=True)
    limit: int = Field(default=10, ge=1, le=10, strict=True)

    @model_validator(mode="after")
    def validate_duration(self):
        if self.min_ms > self.max_ms:
            raise ValueError("The minimum clip length must not exceed the maximum.")
        return self


class AnalysisInput(RankingConfig):
    transcript_id: str


class CandidateView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    rank: int
    start_ms: int
    end_ms: int
    score: float
    features: dict
    reasons: list[str]
    excerpt: str
    timing_quality: str
    state: str
    clip_id: str | None


class AnalysisView(BaseModel):
    id: str
    transcript_id: str
    algorithm: str
    config: RankingConfig
    outcome: str | None
    sampled: bool
    job: JobView


class AnalysisResult(AnalysisView):
    candidates: list[CandidateView]


def view(db, run):
    return AnalysisView(
        id=run.id, transcript_id=run.transcript_id, algorithm=run.algorithm,
        config=run.config, outcome=run.outcome, sampled=run.sampled,
        job=JobView.model_validate(db.get(Job, run.job_id)),
    )


def register(api: APIRouter, engine):
    from .api import ApiError, required

    @api.post("/sources/{source_id}/analyses", response_model=AnalysisView, status_code=202)
    def enqueue_analysis(source_id: str, values: AnalysisInput,
                         idempotency_key: str | None = Header(default=None, min_length=1, max_length=120)):
        with Session(engine) as db, db.begin():
            db.execute(text("BEGIN IMMEDIATE"))
            transcript_duration(db, required(db, Source, source_id))
            transcript = required(db, Transcript, values.transcript_id)
            if transcript.source_id != source_id:
                raise ApiError(422, "transcript_source", "Select a transcript imported for this source.")
            config = values.model_dump(exclude={"transcript_id"})
            if idempotency_key is not None:
                existing = db.scalar(select(Analysis).filter_by(source_id=source_id, request_key=idempotency_key))
                if existing:
                    if existing.transcript_id != transcript.id or existing.config != config:
                        raise ApiError(409, "idempotency_conflict", "This request key already belongs to another analysis.")
                    return view(db, existing)
            job = Job(source_id=source_id, kind="analyze")
            db.add(job)
            db.flush()
            run = Analysis(source_id=source_id, transcript_id=transcript.id, job_id=job.id,
                           algorithm=VERSION, config=config, request_key=idempotency_key)
            db.add(run)
            db.flush()
            return view(db, run)

    @api.get("/sources/{source_id}/analyses", response_model=list[AnalysisView])
    def list_analyses(source_id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            required(db, Source, source_id)
            return [view(db, run) for run in db.scalars(select(Analysis).filter_by(source_id=source_id)
                    .order_by(Analysis.created_at.desc()).limit(50))]

    @api.get("/analyses/{id}/candidates", response_model=AnalysisResult)
    def candidates(id: str):
        with Session(engine) as db:
            db.execute(text("BEGIN"))
            run = required(db, Analysis, id)
            items = db.scalars(select(Candidate).filter_by(analysis_id=id).order_by(Candidate.rank))
            return AnalysisResult(**view(db, run).model_dump(),
                                  candidates=[CandidateView.model_validate(item) for item in items])


def process(engine, claim, update_lease, require_lease):
    started = monotonic()

    def heartbeat():
        nonlocal started
        if monotonic() - started >= 3:
            update_lease(engine, claim)
            started = monotonic()

    update_lease(engine, claim, stage="reading_transcript")
    with Session(engine) as db:
        run = db.scalars(select(Analysis).filter_by(job_id=claim.job_id)).one()
        cues = [Cue(row.start_ms, row.end_ms, row.text) for row in db.scalars(
            select(TranscriptSegment).filter_by(transcript_id=run.transcript_id).order_by(TranscriptSegment.ordinal))]
        duration = transcript_duration(db, db.get(Source, run.source_id), cue_end=max(cue.end for cue in cues))
        tokens = [Token(row.start_ms, row.end_ms, row.text, row.quality == "estimated") for row in db.scalars(
            select(TranscriptWord).join(TranscriptSegment).where(TranscriptSegment.transcript_id == run.transcript_id)
            .order_by(TranscriptSegment.ordinal, TranscriptWord.ordinal))]
    update_lease(engine, claim, stage="ranking")
    items, outcome, sampled = rank(duration, cues, tokens, **run.config, heartbeat=heartbeat)
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        job = require_lease(db, claim)
        saved = db.get(Analysis, run.id)
        saved.outcome, saved.sampled = outcome, sampled
        for position, item in enumerate(items, 1):
            db.add(Candidate(analysis_id=run.id, rank=position, **vars(item)))
        job.state, job.stage = "succeeded", "ready"
        job.lease_token = job.lease_until = None

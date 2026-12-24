# 01 — M2 Transcript Candidate Ranking

**Status** Implemented. Covers the transcript-only path of FR-07 in [PRD v2.0](../../../PRD.md#3-requirements-and-release-gates).

## User Outcome

Clippo can suggest short clips from a prerecorded long-form video such as a 50-minute podcast after the user imports a transcript. Each candidate has bounded source timestamps, an explainable score, and a timing-quality indicator. An explicit transcript version identifies which text produced the suggestions.

This branch delivers the ranking engine, saved analysis runs, and local API. The review branch will add browser controls to preview, accept, or reject suggestions. Until then, manual trimming and export remain available from the existing project page.

## Candidate Generation

Use the stored source duration and ordered transcript cues and words. Normalize text for analysis while preserving original text for excerpts. Apply case folding, Unicode NFKC, and versioned Indonesian and English stopword and filler lists with a neutral fallback for other or unspecified languages.

Generate 30, 45, and 60 second windows from cue starts and a ten-second grid. Snap boundaries to nearby cue edges within five seconds when the result still fits the requested duration and source bounds. Preserve a valid unsnapped range when no boundary qualifies and record the reason. Deduplicate identical windows before scoring. Cap the scoring set at 5,000 windows. When the cap is reached, retain deterministic coverage across the timeline and report that sampling occurred.

The initial minimum usable speech gate is eight normalized lexical tokens and 20% timed cue coverage within a window. Compute coverage from the union of intersecting speech cues so overlapping speakers contribute time once. Skip windows that lack usable text. These thresholds are proposed defaults for review with podcast material.

## Scoring and Overlap

| Component | Weight | Signal |
| --- | ---: | --- |
| Topic relevance | 30% | Cosine similarity to a TF-IDF centroid built from non-overlapping 30-second transcript chunks |
| Opening hook | 25% | Versioned phrase matches within the first five seconds, with repeated phrases counted once |
| Boundary completeness | 25% | Cue and punctuation evidence at the selected boundaries |
| Informative density | 15% | Distinct informative tokens per second, capped at the configured reference rate |
| Non-filler | 5% | Share of lexical tokens outside the filler list |

Renormalize weights when a feature is unavailable. Report individual feature scores, effective weights, timing quality, and reason codes. Scores express heuristic clipping signals for that source.

Sort by score at a fixed precision, then by ascending start and end time. Keep up to ten candidates at or above an initial score of 60 out of 100. Suppress a window if its temporal IoU with a retained window exceeds 0.35 or if the intersection covers more than 80% of the shorter window. Return an explicit empty outcome when the source is too short, transcript coverage is insufficient, or no candidate meets the cutoff. A source without a transcript can still use manual clipping.

## Analysis Lifecycle and API

Store each analysis against one ready source and immutable transcript version. The run records its settings, algorithm version, stage, and result reasons. Create the run and its job in one SQLite transaction. A repeated request with the same idempotency key and payload returns the existing run. A deliberate reanalysis creates a new run without changing any existing clip.

Extend the existing local worker with an explicit analysis job handler. Read the transcript and score windows outside the SQLite write lock. Reuse the current lease and heartbeat rules and publish the complete ordered candidate list in one transaction after checking the lease. The dedicated worker keeps the API responsive. Shares in the existing queue mean analysis can wait behind a media job.

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/api/v1/sources/{id}/analyses` | Enqueue ranking for a selected transcript and return the run and job IDs. |
| GET | `/api/v1/sources/{id}/analyses` | List existing runs for the ready source. |
| GET | `/api/v1/analyses/{id}/candidates` | Read the status, coverage warnings, and paginated candidates for a run. |

The rollout adds SQLite tables. Existing M1 projects, clips, exports, and M2 transcripts retain their current schema and behavior. The analysis uses transcript data already stored on the machine and makes no external requests.

## Acceptance

- Run ranking against a synthetic 50-minute podcast timeline and record candidate count, runtime, and coverage. Include Indonesian or mixed-language cues, topic changes, and gaps. Review an authorized real recording and transcript separately to measure candidate acceptance and needed boundary corrections.
- Verify deterministic order and scores, stable ties, half-open intervals, source and duration bounds, and both overlap rules.
- Verify short sources, sparse transcripts, empty vocabulary, and below-cutoff results. Preserve an explicit result reason when the engine returns zero candidates.
- Verify transcript-source matching, durable enqueue, duplicate requests, and publication after worker recovery. Regeneration must leave previous runs and manual clips available.
- Apply the migration to an existing database and exercise the import, manual trim, and export flows.

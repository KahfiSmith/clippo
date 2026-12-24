# 03 — M2 Transcript Import Technical Plan

| Component | Responsibility |
| --- | --- |
| Transcript parser | Convert the admitted file formats to normalized cues and word records. Validate durations, count limits, text encoding, and timing quality without database access. |
| SQLite and Alembic | Add transcript, segment, and word tables. Allocate a source-local version and persist all rows in one transaction. |
| FastAPI | Reuse the local session and bounded upload contracts. Parse before acquiring the SQLite write lock. Serve versions, cues, and words through bounded pages. |
| SvelteKit | Import a local file, browse versions, seek existing video, and inspect word timing. Show import errors alongside the existing transcript. |

The import returns after the write transaction completes. Media export still processes the existing saved trim revision. The import migration adds tables without backfilling or rewriting M1 media. Downgrading the schema to M1 drops stored transcript data. Preserve the database and original subtitle files before a downgrade.

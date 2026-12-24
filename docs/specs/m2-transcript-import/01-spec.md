# 01 — M2 Transcript Import

**Status** Implemented. Covers FR-04 in [PRD v2.0](../../../PRD.md#3-requirements-and-release-gates).

## User Outcome

A project with a ready local source can import an SRT, WebVTT, or word-timed JSON file. The project displays the imported transcript, its timing quality, and its saved versions. Selecting a cue seeks the existing preview to that cue's source timestamp. A user can still edit and export manual clips while working with transcripts.

The transcript provides the input for future candidate ranking. Ranking, YouTube and replay providers, offline transcription, and caption correction are separate features.

## Import and Timing

| Input | Behavior |
| --- | --- |
| SRT | Read timestamped text blocks. Preserve the cue interval and estimate timing for the words inside it. Accept UTF-8, including a BOM. Report other encodings so the user can re-export as UTF-8. [Library of Congress format description](https://www.loc.gov/preservation/digital/formats/fdd/fdd000569.shtml) |
| WebVTT | Read cue text and times. Use valid inline timestamps as anchors. A span containing one word keeps its supplied boundaries. Divide spans containing several words into estimated intervals. Cue styling is outside the transcript display. [WebVTT specification](https://www.w3.org/TR/webvtt/) |
| Clippo JSON v1 | Accept `schema_version: 1` and a `segments` array. Every segment provides `start_ms`, `end_ms`, and `words`; every word provides `text`, `start_ms`, and `end_ms`. A segment can optionally supply display text. Retain valid supplied word times. |

Store integer source milliseconds using half-open intervals. Every cue must fit within the source's probed duration. Every supplied word must have positive duration, fit its segment, and follow the previous word without overlap. Overlapping cues can represent simultaneous speakers. Preserve them in deterministic source order and show a warning for the import.

For estimated timing, split visible text into whitespace-delimited tokens while preserving punctuation. Give each token at least one millisecond, then distribute remaining time proportionally by token length. Reject spans that are too short for the token count and identify the affected cue. This is a timing heuristic for scripts with whitespace-delimited words. The UI labels estimated words, including in a file with a mixture of supplied and estimated timing.

Reject malformed timestamps, unsupported JSON versions, empty transcript files, and times outside the source. Display caption content as text. Preserve cue line breaks and the visible text after stripping supported caption markup. Escape any text that resembles HTML on rendering.

## Storage and API

M1's `Source` already has a stable ID and probed duration. Associate each import with that ID. Add transcript, segment, and word records through an additive SQLite migration. Store format, file hash, parser version, optional language metadata, and timing quality. Keep prior versions immutable so a later analysis can reference a specific transcript ID.

Parse and validate the bounded upload before opening the write transaction. In that transaction, check source readiness, reuse an identical import, or insert the transcript, segments, and words together. A unique key on source, format, file hash, parser version, and normalized language metadata protects retries and concurrent imports. The limits are 2 MiB, 10,000 cues, and 50,000 words. The normalized transcript is stored locally. The original subtitle file remains with the user.

| Method | Route | Result |
| --- | --- | --- |
| POST | `/api/v1/sources/{id}/transcripts` | Stream one subtitle file and return the created or existing version. Reuse the local mutation nonce and error envelope. |
| GET | `/api/v1/sources/{id}/transcripts` | List available versions with timing summaries. |
| GET | `/api/v1/transcripts/{id}/segments` | Return a bounded page of cues for the selected version. |
| GET | `/api/v1/transcripts/{id}/segments/{ordinal}/words` | Return a bounded page of word timing for one cue. |

Bounded local text imports can finish in their HTTP request and return after commit. This keeps retry behavior straightforward when a response is interrupted. Run parsing off the API event loop and keep it outside the SQLite write lock. The media worker continues to handle the existing video jobs. Add worker-based transcript processing if later providers or measured latency justify it.

The SvelteKit project page owns the temporary import state and version selection. The API owns persisted versions and validated timing. A failed upload displays an actionable message while preserving access to existing versions. Update the generated client types with the API contract.

## Acceptance

- Import all three formats and verify exact supplied word times, deterministic estimates, and mixed timing labels using Indonesian and English fixtures.
- Accept valid overlapping cues. Reject invalid JSON, non-UTF-8 input, out-of-range timestamps, and inputs over the limits without storing a partial transcript.
- Import the same file twice and return the same version. Import a different file to the same source and keep both versions available after restart.
- Upload, select a version, and seek from a cue in the browser. Render caption markup and punctuation safely as text.
- Apply the migration to an M1 database and verify the existing manual trim and export flow.

[Clarifications](02-clarify.md) · [Technical Plan](03-plan.md) · [Tasks](04-tasks.md) · [Evidence](05-evidence.md)

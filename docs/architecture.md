# Architecture

The integrated web application uses a static SvelteKit client, FastAPI, a separate media worker, and SQLite. The diagram also applies to the target MVP.

```mermaid
flowchart LR
  Web[SvelteKit in browser] --> API[FastAPI on loopback]
  API --> DB[(SQLite WAL)]
  Worker[Python worker] --> DB
  Worker --> FFmpeg[FFmpeg and libass]
  FFmpeg --> Storage[Local media storage]
  API --> Storage
```

- The API validates requests, stores projects and clip revisions, and enqueues jobs.
- The worker runs media jobs from a durable queue. Each export uses the clip revision snapshot selected at enqueue time.
- The editor follows media playback time. Transcript timestamps are source-relative. Overlay timestamps are clip-relative.
- Automatic ranking uses replay and transcript signals. When both are unavailable, the project offers manual clipping. The interface displays the effective analysis mode.

## Local Media Workflow

1. The browser streams one local source to the API. The API stages the file and durably enqueues an import.
2. The worker probes and hashes the source, creates a seekable proxy, and publishes asset metadata.
3. The browser saves source-relative trim bounds. The API requires the expected clip revision for updates and export.
4. The worker checks the original checksum, renders the queued snapshot with FFmpeg, verifies the result, and publishes it atomically. The browser fetches it by asset ID.

## Milestones

| Milestone | Exit gate |
| --- | --- |
| M0 | Measure trim accuracy, audio sync, caption parity, and replay availability |
| M1 | Import local media, generate a proxy, trim manually, export MP4, and preserve project data across restart |
| M2 | Import transcripts, rank candidates deterministically, and review suggestions |
| M3 | Edit crop and timeline, autosave revisions, and undo edits |
| M4 | Load custom fonts, correct word timing, and verify five caption effects |
| M5 | Version templates, apply them in batches, and export clips independently |
| M6 | Verify recovery, security, cleanup, and performance |

## Editor and Rendering

Candidate acceptance creates a manual clip. Editor saves use additive immutable document revisions. A render captures the current clip selection and document in its export row. The worker verifies the source and referenced assets before composing the video. The browser preview and the burn-in path share a caption rasterizer. Template application materializes a new editor revision per target after a batch revision check.

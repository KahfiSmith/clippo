# Architecture

Clippo is at the M0 planning stage. The diagram shows the target MVP architecture from the PRD.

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

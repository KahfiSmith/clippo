# Architecture

The web application uses a static SvelteKit client, FastAPI, a separate media worker, and SQLite.

```mermaid
flowchart LR
  Web[SvelteKit in browser] --> API[FastAPI on loopback]
  API --> DB[(SQLite WAL)]
  Worker[Python worker] --> DB
  Worker --> FFmpeg[FFmpeg compositor]
  Worker --> Captions[Pillow caption rasterizer]
  Worker --> ASR[Faster Whisper]
  Worker --> Tracking[OpenCV YuNet]
  Worker --> Downloader[yt-dlp for YouTube exports]
  FFmpeg --> Storage[Local media storage]
  API --> Storage
```

- The API validates requests, stores projects and clip revisions, and enqueues jobs.
- The worker runs media jobs from a durable queue. Each export uses the clip revision snapshot selected at enqueue time.
- The editor follows media playback time. Transcript timestamps are source-relative. Overlay timestamps are clip-relative.
- The Clipper can scan public YouTube heatmaps or take manual ranges. Transcript analysis ranks candidates in a separate, source-relative review workflow.

## Local Media Workflow

1. The browser streams one local source to the API. The API stages the file and durably enqueues an import.
2. The worker probes and hashes the source, creates a seekable proxy, and publishes asset metadata.
3. The browser saves source-relative trim bounds. The API requires the expected clip revision for updates and export.
4. The worker checks the original checksum, renders the queued snapshot with FFmpeg, verifies the result, and publishes it atomically. The browser fetches it by asset ID.

## YouTube Clip Workflow

1. A project stores a canonical watch URL and video ID. The heatmap endpoint parses timing markers and video metadata from the public watch page.
2. Direct generation queues a job and a revision snapshot for each range. The worker first checks for a retained clean segment for the same video ID and exact time range. It verifies the segment checksum and gives the job its own file link, so the source project can be removed independently. When no usable segment is stored, the worker downloads with yt-dlp and FFmpeg. It probes each attempt before accepting it and can retry a failed transfer or unreadable file with HLS once. Attempts isolate partial files and share a download deadline.
3. The worker applies the chosen crop, title, and captions and publishes a verified MP4 through the same export library. Follow speaker uses YuNet faces and audio-gated mouth motion. Follow person combines the face detector with optical flow across the face and upper torso, then interpolates a rate-limited horizontal crop path. A fixed crop keeps the selected anchor for the entire clip.
4. When direct YouTube transcription produces timed words, the worker also publishes the clean segment and its clip-relative cues in the same job transaction. Subtitle corrections create a new clip revision and export with its own edit snapshot. The worker verifies and reuses the clean segment and original crop path for the corrected render. Earlier MP4s and edits remain available in Exports.

If a matching local MP4 is attached, generation reads that managed source and uses the local render path. Direct YouTube and local-media generation share the title and subtitle controls in the Clipper.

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

Candidate acceptance creates a manual clip. Editor saves use additive immutable document revisions. A render captures the current clip selection and document in its export row. The worker verifies the source and referenced assets before composing video. Editor caption frames, template frame previews, and the burn-in path share the Pillow rasterizer. The Clipper shows a live style sample before a transcript or media render exists. The font catalog resolves built-in IDs, supported font files from the package font directory, and uploaded assets in the local library. The worker resolves the chosen font over the same catalog used by the browser. Template application materializes a new editor revision per target after a batch revision check.

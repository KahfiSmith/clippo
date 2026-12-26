# Security

Clippo targets a single user on a local machine. Video files, transcripts, fonts, templates, and user-entered text cross the application's trust boundary.

| Risk | Planned control |
| --- | --- |
| Cross-origin requests to localhost | Bind to loopback, validate Host and Origin, and require a nonce for mutations |
| File access outside managed storage | Resolve managed media by asset ID. Built-in and local-folder fonts resolve by catalog ID. The font scan skips symlinks and filters by extension, size, and header. Export copies use the destination explicitly set in Settings. |
| Malicious media or fonts | Keep parsers updated and limit subprocess runtime and resources |
| Injection through text or media filters | Render text safely and pass subprocess arguments as an array |
| Oversized files or low disk space | Stream uploads with size limits, check space before processing, and require explicit cleanup |
| Unauthorized network access | Require authorized sources, allowlist providers, and validate redirects and destination addresses |

M0 uses synthetic media and a local preview. The replay feasibility assessment records the access evidence available. Each milestone's evidence document lists the runtime controls that were exercised.

## M1 Controls Exercised

- Local-only bind, Host and Origin validation, per-process mutation nonce, and cross-site request denial.
- Streamed upload with declared length, 8 GiB cap, disk preflight, and generated storage paths. Files are probed with the local MOV-family parser and network protocols are excluded.
- Media responses use registered IDs. Managed originals are available to the worker. Preview and download paths serve proxies and exports.
- Queue claims and output publication use lease tokens. FFmpeg runs as a bounded argument-list subprocess. Normal failures remove attempt output.

See [M1 evidence](specs/m1-manual-clipping/05-evidence.md) for the verification scope. Parser isolation and broader recovery and cleanup verification are part of the M6 hardening work.

## YouTube and Model Downloads

Heatmap scanning reads bounded public watch-page HTML for a validated video ID. Direct YouTube exports invoke `yt-dlp` for the requested range using a canonical watch URL. Clippo disables playlists and browser-cookie import in that command and enables the downloader's GitHub EJS component. The optional HLS retry uses the same video ID and time range. Worker diagnostics report a failure category and exit status without exposing raw downloader output. Inline previews load a YouTube embed from `www.youtube-nocookie.com`, and thumbnails are loaded from `i.ytimg.com`. Segment playback commands go only to the active YouTube iframe. Clippo checks both the iframe window and origin before processing playback messages. Named Whisper models and YuNet can also require a first-run network download. See [Local Operations](operations.md) for local model paths and provider requirements.

## Transcript Imports

Transcript input uses the local mutation nonce and a 2 MiB streamed upload limit. Parsing checks UTF-8, timing bounds, and cue and word counts before writing to SQLite. Cue and word text is rendered as escaped text in the project panel. Transcript data stays in the local database.

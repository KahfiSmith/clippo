# API Contract

Clippo serves the local API under `/api/v1`. The packaged app uses the API's origin, and the dev frontend forwards API requests to loopback. The client retrieves an in-memory nonce from `GET /session` and sends it as `X-Clippo-Nonce` with the same-origin `Origin` on mutations.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/session` | Issue a nonce for local mutations |
| GET, POST | `/projects` | List and create projects |
| POST | `/projects/youtube` | Create a project from a YouTube video link |
| GET, PATCH | `/projects/{id}` | Read or rename an active project |
| POST | `/projects/{id}/trash`, `/projects/{id}/restore` | Hide or restore a project |
| DELETE | `/projects/{id}` | Purge a trashed project using a request body with its exact name. The web app fills in the name after confirmation. |
| POST | `/projects/{id}/sources/upload?filename=...` | Stream one local video as `application/octet-stream` with `Content-Length` |
| GET | `/sources/{id}` | Read source metadata, optional import job, and optional YouTube URL |
| POST | `/sources/{id}/clips` | Create a manual clip |
| GET, PUT | `/clips/{id}/editor` | Read the trim or save one with an expected revision |
| POST | `/exports` | Queue the specified clip revision |
| GET | `/exports/{id}` | Read export and job status |
| GET | `/jobs/{id}` | Read job state, stage, and failure |
| GET | `/assets/{id}/content` | Serve a preview or export by opaque ID, including byte ranges |

Import and export return `202` after committing their queue transaction. Repeating an export for a nonfailed job with the same clip revision returns its existing receipt. Stale clip writes or exports return `409`. Invalid input returns `422`, oversized uploads return `413`, and storage failures return `507`. Error fields are `code`, `message`, `details`, `retryable`, and `request_id`.

Request validation errors with code `invalid_input` include up to 10 issues in `details.fields`. Each issue has a `location` array and a `message`. The location starts with `body`, `query`, or `path` and includes any nested field names and zero-based array indices. The response omits rejected values.

For completed direct YouTube exports, `subtitles_editable` indicates that Clippo retained automatic subtitles and the clean segment. `GET /exports/{id}/subtitles` returns clip-relative cues, the selected export's edits and `offset_ms`, and the current clip revision. `POST /exports/{id}/subtitles` accepts `expected_revision`, the full `edits` map keyed by zero-based `cue.word` ordinals, and an optional `offset_ms`. Word edits keep unshifted start and end times. An omitted offset keeps the value from the selected export. A positive offset delays display and a negative offset advances it. A changed request queues a new export (`202`) while preserving earlier renditions. A stale revision returns `409`.

The UI polls active work once per second and shows reported stages. Video seek and download use Starlette's file responses. [Starlette response documentation](https://starlette.dev/responses/)

## YouTube Projects

Send `{"url":"https://youtu.be/abcdefghijk","name":"Interview"}` to `POST /projects/youtube`. The name is optional. Clippo validates the URL locally and returns the canonical watch URL under `source.youtube.watch_url` in project details. The source initially has a null `job` and `proxy_id`.

A YouTube project supports timed transcript import and ranking as soon as it is created. Timestamp review uses the stored watch URL. The web app can open it at the candidate start or build an embedded preview for a selected range. When media is absent, Clippo bounds transcript imports to four hours and ranks within the selected transcript's cue coverage from source time zero.

- `GET /sources/{id}/youtube/moments?seconds=45&padding=0&limit=10` requests public Most Replayed timing metadata and returns ranked, deduplicated ranges and optional video details. The status distinguishes available moments, missing markers, and an unreachable metadata source.
- `POST /sources/{id}/youtube/clips` queues segment downloads and MP4 rendering via `yt-dlp`. Each request takes 1–10 ranges, each between 100 ms and 10 minutes. If the first stream fails, the worker can retry with HLS under the same download deadline. The **Title & subtitles** panel sends the selected title and caption styling in the same request. It can use an existing project transcript or pass a `whisper_model` and optional `language: "id"` to transcribe each downloaded segment.
- `POST /sources/{id}/transcribe` accepts a model and optional `language: "id"`. Successful transcription jobs expose the resulting `transcript_id` in their job response.
- `POST /sources/{id}/youtube/generate` renders ranges against an attached local MP4. `POST /sources/{id}/generate` is the equivalent endpoint for a local source without a YouTube reference. Both validate the ranges and caption transcript against the source.

The generation endpoints take a `request_id` UUID, `clips`, and optional `layout`, `aspect`, `speaker_fallback`, `captions`, and `title_overlay`. Supported layouts are `center`, `left`, `right`, `split-left`, `split-right`, `auto`, and `person`. The `auto` layout follows the active speaker. The `person` layout uses visual motion to follow one person. For both, `speaker_fallback` selects the initial crop. Reusing the same UUID, source, and input returns the original export receipts. Changing the input with the same UUID returns `409`.

`title_overlay.position` accepts `top`, `center`, `lower`, or `bottom`. `lower` centers the title and background 67.5% of the way down the output frame. `title_overlay.background_style` selects `compact` or `full`. Compact wraps to at most two lines, with the strip fitting the text inside 85% of the layer width. The optional `size` sets the target font size at the reference render resolution. Omitting `background_style` uses the existing full-width rendering.

Use the standard source upload route with `matched_reference=true` to attach an authorized MP4 with matching timing. The upload retains the source ID and its existing transcript versions and analysis results. The worker checks that all imported cues fit within the file's duration before publishing the local preview. A failed attachment can be replaced using the same route. Candidate acceptance, local transcription, and editing require a playable local source.

## Transcript Import

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/sources/{id}/transcripts?filename=...&format=srt\|vtt\|json&language=...` | Stream an `application/octet-stream` subtitle file with `Content-Length`. The language parameter is optional. |
| GET | `/sources/{id}/transcripts` | List versions newest first using `offset` and `limit`. |
| GET | `/transcripts/{id}/segments` | Page cues in source order. |
| GET | `/transcripts/{id}/segments/{ordinal}/words` | Page words and their `provided` or `estimated` timing labels. |
| GET | `/providers/asr` | List available Whisper model names and the active local model configuration. |
| POST | `/sources/{id}/transcribe` | Queue transcription for a ready source with audio. Accepts an optional model name. |

The import returns `201` for a new version or `200` for a matching existing version. A local-file source whose preview is unready returns `409`. The parser reports malformed content or out-of-range times as `422`. All list responses use `items` and a nullable `next_offset`. Cue and word ordinals start at zero.

See [the M2 spec](specs/m2-transcript-import/01-spec.md) for the Clippo JSON schema, timestamp policy, and size limits.

## Ranking and Candidate Review

- `POST /sources/{id}/analyses` captures a transcript version and ranking settings. An `Idempotency-Key` can reuse an identical request.
- `GET /sources/{id}/analyses` lists runs and `GET /analyses/{id}/candidates` returns their candidates and job status.
- `PATCH /candidates/{id}` accepts, rejects, or restores a suggestion. Accepting the same candidate again returns its existing clip ID.

## Editor, Templates, and Exports

- `GET|PUT /clips/{id}/document` reads or saves a complete editor document with an expected revision. Manual trim clients can continue using `/clips/{id}/editor`.
- `GET /clips/{id}/caption-frame` returns the shared raster layer for a saved frame. `GET /clips/{id}/caption-file` downloads plain text captions.
- `GET /library/fonts` lists the bundled fonts, other supported fonts in the package font folder, and uploaded fonts. `POST /library/fonts` uploads a TTF or OTF. `GET /library/{id}/content` serves the font bytes used by preview. The `animotion` effect supports editable font and colors, while `typewriter` reveals letters progressively. The `single-word-pop` effect displays one timed word at a time, centered horizontally, and uses the selected `y` position.
- `/templates` provides CRUD, JSON and portable asset bundles, and batch application. An apply request can preview the result before saving it. `POST /templates/{id}/preview-frame` provides a rendered PNG for one proposed clip.
- `POST /exports/batch` captures the requested clip revisions and places independent jobs in the persistent queue.
- `GET /jobs/events` streams activity snapshots with encoder progress. `GET /worker/status` reports the worker heartbeat. `POST /jobs/{id}/cancel` and `POST /jobs/{id}/retry` control eligible jobs.
- `GET /diagnostics` reports local capabilities. `GET|POST /storage/cleanup` previews and removes eligible orphan renders using a matching preview stamp.
- `GET /sources/{id}/storyboard` serves the cached timeline contact sheet generated from the source proxy.
- `GET|PUT /settings/export-folder` reads or sets the destination and auto-save preference. `POST /exports/{id}/save` copies a completed export to that destination.

Regenerate the TypeScript contract after changing API schemas.

```sh
mkdir -p out
uv run --locked --project apps/backend python -c 'import json; from clippo.api import app; print(json.dumps(app.openapi()))' > out/openapi.json
pnpm --dir apps/web generate:api "$PWD/out/openapi.json"
```

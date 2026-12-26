# Integrated MVP Evidence

This page records the original MVP verification run and its provider limits at the time. See [Local Operations](operations.md) and the [API Contract](api.md) for the current Clipper, export, and provider behavior.

## Local Handoff

Run `./scripts/dev.sh built` from the integrated release branch and open <http://127.0.0.1:8765>. Follow the first-test flow in the [README](../README.md).

The main supported workflow uses an authorized prerecorded video and timed transcript. Import, candidate review, the layered editor, animated captions, template application, and batch exports are connected in one web app.

## Verification

| Check | Result |
| --- | --- |
| `./scripts/verify.sh` | OpenAPI client matched, Svelte checks reported zero errors and warnings, the static build completed, and all 32 automated tests passed. |
| Packaged browser | Imported a prerecorded synthetic timeline, ranked clips, accepted a candidate, edited layout and captions, saved a template, applied it to two clips, downloaded two playable portrait H.264 outputs, and reopened the project after restart. |
| Caption render | Compared four decoded frames for each of the five effects against the shared raster preview, using the installed Liberation Sans Bold font. Measured text bounds stayed within four output pixels on these frames. |
| Existing data | Upgraded an M1 database and exercised transcript import and export against the original clip. |
| Media | Verified exact source frame IDs and audio timing on the separate M1 fixture. Both composed batch outputs passed full decode in the integrated test. |
| Frontend dependency audit | The SvelteKit upgrade resolved the high-severity advisory found during release verification. The follow-up pnpm audit returned no known vulnerabilities. [SvelteKit advisory](https://github.com/sveltejs/kit/security/advisories/GHSA-3r8g-jcqq-3p5j) |
| Queue and disk | Verified expired cancellation, retry, stale cleanup rejection, preservation of the managed original and proxy, and backup verification and restore into a fresh directory. |
| Templates | Verified a portable image bundle round trip. A batch apply with a stale revision rolled back the earlier clip update. |

The follow-up browser run also verified a bounded candidate preview, storyboard availability, drag-to-trim with undo, layer repositioning, and actual template preview pixels. A 1080 × 1920 captioned export with Liberation Serif produced monotonic FFmpeg progress. API checks covered project rename, trash, restore, confirmed removal of managed files, and stale-worker detection.

A separate VFR fixture with a 90-degree rotation was imported as a 180 × 320 preview and retained its presentation duration.

## Long-Form Benchmark

On the local machine, the 50-minute synthetic podcast timeline was 21,226,664 bytes at 160 × 90 and 5 fps. It contained visual timecode and was silent. Its separate SRT contained 580 cues with topic changes and gaps.

| Step | Wall time |
| --- | ---: |
| Upload, probe, and proxy | 4.88 s |
| Transcript upload and parsing | 0.06 s |
| Analysis enqueue and ranking | 0.30 s |
| Render accepted 44-second candidate with word-pop captions | 8.77 s |

Clippo returned ten suggestions at the default cutoff and rendered source time 07:10–07:54 as a 44-second, 720 × 1280 MP4. The fixture measures a repeatable workload. Editorial quality, hardware performance on high-resolution real recordings, and broader media compatibility require separate measurements.

## Provider and Release Limits

- The main local flow uses an imported transcript. Offline ASR remains opt-in. An isolated CPU INT8 test with the Systran Whisper Tiny model transcribed the local speech fixture to 11 estimated word timestamps. A repeated request reused the successful job. The default running instance uses imported transcripts unless a model is configured. [Systran model card](https://huggingface.co/Systran/faster-whisper-tiny)
- YouTube reference inspection supports metadata with an authorized API key. The no-key path and accepted URL forms were verified locally. Replay stays unavailable through the configured provider. [YouTube Data API video resource](https://developers.google.com/youtube/data/reference/rest/v3/videos)
- The application is served on loopback. The final build is ready for the product owner's manual test of the local workflow.

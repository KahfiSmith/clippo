# 05 — M1 Evidence

## Environment

- Python 3.13.12 with uv 0.10.12, Node 22.23.4, and pnpm 10.32.1.
- FFmpeg and FFprobe 8.1.3, Google Chrome 158, and Playwright 1.66.1.
- The audible fixture reuses the system ALSA `Front_Center.wav` test sample as an audio marker. The repo contains no recording or generated fixture assets.

## Verification

| Check | Result |
| --- | --- |
| `pnpm --dir apps/web check` | 0 errors and 0 warnings |
| `pnpm --dir apps/web build` | Static production build passes. The installed Svelte toolchain emits a deprecation warning in a SvelteKit-generated component. |
| `uv run --locked --project apps/backend pytest -q -s tests/test_m1.py` with `CLIPPO_TEST_AUDIO` set | All three tests pass with audible input |
| Same suite with `CLIPPO_TEST_AUDIO` unset | All three tests pass with silent input |
| Alembic migration and `alembic check` | Created a fresh database and found no schema drift |
| OpenAPI generation | Regenerated the TypeScript types with no diff |
| `./scripts/dev.sh` with isolated storage | Vite proxied session, project creation, and project reads on the same origin |

## Behavior Observed

- The packaged browser test created a project, imported video, played the saved selection, downloaded the export, and reopened the same project and clip after stopping and restarting both processes.
- The 25 fps fixture exported `[1040, 2720)` ms as 42 consecutive video frames, with source frame IDs 26–67. The export decoded fully as H.264. Audible exports retained AAC. Silent exports contained no audio stream.
- The audio marker was detected at 2060 ms in the source and 1020 ms in the export, after applying the 1040 ms trim start. The verifier checks the expected shift within 20 ms using 10 ms PCM windows.
- API tests exercised localhost mutation controls, upload cap, invalid-media retry, seekable byte ranges, trim bounds, revision conflicts, duplicate export requests, snapshot isolation, stale lease rejection, and lease recovery.

## Known Limits

The smoke tests use short CFR fixtures. Wider decoder, VFR, rotation, hardware, and long-media coverage are future media checks. Progress reports stages via polling. Job cancellation, SSE, and general orphan cleanup remain follow-ups. Replay and animated captions require their own milestones.

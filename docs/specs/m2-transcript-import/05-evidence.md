# 05 — M2 Transcript Import Evidence

## Verification

| Check | Observed result |
| --- | --- |
| `pnpm --dir apps/web check` | Zero errors and warnings. |
| `pnpm --dir apps/web build` | Static build completed. SvelteKit-generated code emitted the existing Svelte deprecation warning. |
| `CLIPPO_TEST_AUDIO=/usr/share/sounds/alsa/Front_Center.wav uv run --locked --project apps/backend pytest -q tests` | 23 passed, including the M1 browser, media, and restart regressions. |
| Migration from `0001` to `0002` | Existing project and manual clip remained accessible. Import and export succeeded after the upgrade, and `alembic check` reported no schema drift. |
| Local boundary smoke check | Parsed and stored a 550,000-byte synthetic SRT with 10,000 cues and 50,000 words. One run took 0.09 s to parse and 0.53 s to write. This is a local fixture measurement. |

## Behavior Observed

- The API imported SRT, WebVTT, and Clippo JSON. Tests checked retained punctuation, deterministic estimated intervals, supplied word times, and mixed timing in WebVTT.
- Simultaneous identical uploads returned one new version and one matching receipt. Three distinct versions remained available after an API restart. Cue and word pages advanced from the expected ordinals.
- Malformed and oversized imports returned actionable errors without creating a version.
- In Chrome, the project displayed timing labels, exposed per-word timestamps, switched versions, and sought to 500 ms when the user selected the corresponding cue. HTML-like user text rendered literally. The previous version remained visible after an invalid upload, and the latest version loaded on reopen.

## Coverage Limits

SRT support assumes UTF-8 text captions. Word estimation uses whitespace boundaries. YouTube caption ingestion, ASR, candidate ranking, and timeline caption rendering have separate acceptance gates.

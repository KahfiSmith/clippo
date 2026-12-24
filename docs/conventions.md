# Development Conventions

- Store media timestamps as integer milliseconds. Use half-open intervals `[start_ms, end_ms)`.
- Distinguish source time from clip-relative time in field names and fixtures.
- Keep media files outside the database. Test with synthetic fixtures or media cleared for use.
- Record the tool versions and commands actually run in `05-evidence.md`.
- Once the API exists, keep generated client types in sync with the OpenAPI contract.

The PRD specifies Python with uv and SvelteKit with pnpm. M0 verification covers FFprobe inspection, MP4 decoding, audio and video sync, and comparison of browser and export frames. Setup commands will be documented with the implementation.

## M1 Verification

```sh
pnpm --dir apps/web check
pnpm --dir apps/web build
uv run --locked --project apps/backend pytest -q tests/test_m1.py
```

Set `CLIPPO_TEST_CHROME` if Chrome or Chromium is outside PATH. Set `CLIPPO_TEST_AUDIO` to a local, authorized, nonmusical WAV containing a distinct audio onset to include the sync check. Without this variable the fixture and expected outputs are silent. The browser workflow test requires the built frontend.

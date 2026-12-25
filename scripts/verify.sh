#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mkdir -p out
if [[ -z "${CLIPPO_TEST_CHROME:-}" ]] && ! command -v google-chrome >/dev/null && ! command -v chromium >/dev/null; then
  echo "Install Chrome or Chromium, or set CLIPPO_TEST_CHROME for the browser verification." >&2
  exit 1
fi
uv sync --locked --project apps/backend --extra asr
pnpm --dir apps/web install --frozen-lockfile
uv run --locked --project apps/backend python -c 'import json; from clippo.api import app; print(json.dumps(app.openapi()))' > out/verify-openapi.json
pnpm --dir apps/web exec openapi-typescript "$PWD/out/verify-openapi.json" -o "$PWD/out/verify-schema.d.ts"
cmp apps/web/src/lib/api/schema.d.ts out/verify-schema.d.ts
pnpm --dir apps/web check
pnpm --dir apps/web build
uv run --locked --project apps/backend pytest -q tests

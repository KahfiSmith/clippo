#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

mode="${1:-dev}"
if [[ "$mode" != dev && "$mode" != built ]]; then
  echo "Usage: $0 [dev|built]" >&2
  exit 2
fi

for tool in uv pnpm ffmpeg ffprobe; do
  if ! command -v "$tool" >/dev/null; then
    echo "Missing required tool: $tool" >&2
    exit 1
  fi
done

backend_extras=()
if [[ -n "${CLIPPO_ASR_MODEL:-}" ]]; then
  backend_extras+=(--extra asr)
fi
uv sync --locked --project apps/backend "${backend_extras[@]}"
pnpm --dir apps/web install --frozen-lockfile
if [[ "$mode" == built ]]; then
  pnpm --dir apps/web build
fi
uv run --no-sync --project apps/backend alembic -c apps/backend/alembic.ini upgrade head

pids=()
cleanup() {
  if (( ${#pids[@]} )); then
    kill "${pids[@]}" 2>/dev/null || true
    wait "${pids[@]}" 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

uv run --no-sync --project apps/backend uvicorn clippo.api:app --host 127.0.0.1 --port 8765 &
pids+=("$!")
uv run --no-sync --project apps/backend python -m clippo.worker &
pids+=("$!")

if [[ "$mode" == dev ]]; then
  pnpm --dir apps/web dev --port 5173 &
  pids+=("$!")
  echo "Clippo development URL http://127.0.0.1:5173"
else
  echo "Clippo built app URL http://127.0.0.1:8765"
fi

wait -n "${pids[@]}"

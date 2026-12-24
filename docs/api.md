# API Contract

M1 serves the local API under `/api/v1`. The packaged app uses the API's origin, and the dev frontend forwards API requests to loopback. The client retrieves an in-memory nonce from `GET /session` and sends it as `X-Clippo-Nonce` with the same-origin `Origin` on mutations.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/session` | Issue a nonce for local mutations |
| GET, POST | `/projects` | List and create projects |
| GET | `/projects/{id}` | Read source, clips, and export status |
| POST | `/projects/{id}/sources/upload?filename=...` | Stream one local video as `application/octet-stream` with `Content-Length` |
| GET | `/sources/{id}` | Read source metadata and import job |
| POST | `/sources/{id}/clips` | Create a manual clip |
| GET, PUT | `/clips/{id}/editor` | Read the trim or save one with an expected revision |
| POST | `/exports` | Queue the specified clip revision |
| GET | `/exports/{id}` | Read export and job status |
| GET | `/jobs/{id}` | Read job state, stage, and failure |
| GET | `/assets/{id}/content` | Serve a preview or export by opaque ID, including byte ranges |

Import and export return `202` after committing their queue transaction. Repeating an export for a nonfailed job with the same clip revision returns its existing receipt. Stale clip writes or exports return `409`. Invalid input returns `422`, oversized uploads return `413`, and storage failures return `507`. Error fields are `code`, `message`, `details`, `retryable`, and `request_id`.

The UI polls active work once per second and shows reported stages. Video seek and download use Starlette's file responses. [Starlette response documentation](https://starlette.dev/responses/)

Regenerate the TypeScript contract after changing API schemas.

```sh
mkdir -p out
uv run --locked --project apps/backend python -c 'import json; from clippo.api import app; print(json.dumps(app.openapi()))' > out/openapi.json
pnpm --dir apps/web generate:api "$PWD/out/openapi.json"
```

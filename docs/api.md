# API Contract

M0 exercises fixture and render contracts through a CLI and local browser preview. The table summarizes the draft M1 API from [PRD v2.0, section 7](../PRD.md#7-api-contract-blueprint).

All routes use the `/api/v1` prefix. Asynchronous operations return `202` and a job ID after the queue transaction commits. Media endpoints use opaque asset IDs.

| Method | Route | Purpose |
| --- | --- | --- |
| GET, POST | `/projects` | List and create projects |
| GET | `/projects/{id}` | Read a project |
| POST | `/projects/{id}/sources/upload` | Upload local video |
| GET | `/sources/{id}` | Read source metadata and import status |
| POST | `/sources/{id}/clips` | Create a manual clip |
| GET, PUT | `/clips/{id}/editor` | Read and save clip revisions |
| POST | `/exports` | Enqueue an export from a revision snapshot |
| GET | `/jobs/{id}` | Read job status |
| GET | `/assets/{id}/content` | Serve media with byte-range support |

The PRD defines errors with `code`, `message`, `details`, `retryable`, and `request_id`. The M1 specification will confirm the endpoint subset and OpenAPI schemas.

# 03 — M1 Technical Plan

| Component | Implementation |
| --- | --- |
| SvelteKit | Project list, creation form, and project workspace with a video element, timeline, clip form, and exports |
| FastAPI | Validation, localhost session controls, bounded upload, revision checks, and asset-ID media serving |
| SQLAlchemy and Alembic | Initial SQLite WAL schema for projects, source and output assets, clips, exports, and jobs |
| Python worker | Lease-based claiming, probe and checksum, proxy creation, render from original, and fenced output publication |
| Verification | Run policy and state tests and drive the built app with Playwright. Decode output, compare frame IDs, measure audio sync, and restart API and worker. |

An upload is streamed to a temporary file. A short write transaction registers the source and import job after moving the complete staged file into managed storage. Import publishes the metadata and proxy together. Export verifies the original checksum, renders to a lease-specific temp path, and registers the output only after verification and atomic rename.

The browser requests the app and media over the same origin. The packaged build uses the static SvelteKit fallback for project URLs. [SvelteKit static adapter documentation](https://svelte.dev/docs/kit/adapter-static)

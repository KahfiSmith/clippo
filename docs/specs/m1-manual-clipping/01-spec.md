# 01 — M1 Manual Clipping

**Status** Implemented and verified on the local environment described in [Evidence](05-evidence.md).

## Goal

A user can create a project, import a local video, preview it, save one or more manual cuts, and download an MP4. The saved project, cuts, and exports remain available after a process restart.

## Scope

| Requirement | Acceptance |
| --- | --- |
| Local ingest | Probe a managed source copy, compute its checksum, and generate a seekable preview |
| Editing | Preview a selection, set start and end, validate its bounds, and save a revision |
| Export | Read the original, use the queued revision, retain source audio when present, and publish a playable MP4 |
| Persistence | Persist job state and clip revisions in SQLite. Reopen the project and previous export after restart |
| Local operation | Bind to loopback and stream only registered preview or export assets |

The active project uses one successful source. The editor supports multiple clips per source. This milestone covers manual clipping. Automatic ranking, captions, aspect ratio editing, templates, SSE, and batch operations belong to later milestones.

[Clarifications](02-clarify.md) · [Technical Plan](03-plan.md) · [Tasks](04-tasks.md) · [Evidence](05-evidence.md)

# Clippo Documentation

Clippo is a local-first app for turning long videos into editable, exportable clips. [PRD v2.0](../PRD.md) defines the product scope, baseline decisions, and release gates.

## Reference Docs

- [Run and use Clippo](../README.md) — local launch modes, YouTube segments, Local MP4, and styling.
- [Title Overlay Preview](previews/title-overlay/README.md) — sample clips comparing title shape, position, size, and opacity.

- [Architecture](architecture.md) — system boundaries, media flow, and milestones.
- [API Contract](api.md) — current local API for clipping, transcripts, captions, templates, and exports.
- [Security](security.md) — trust boundaries and planned controls.
- [Development Conventions](conventions.md) — media time, fixtures, and verification.
- [Architecture Decision Records](adr/README.md) — design decisions and their status.
- [MVP Completion](mvp-completion.md) — original delivery scope and handoff gates.
- [MVP Evidence](mvp-evidence.md) — baseline browser, render, and recovery measurements.
- [Local Operations](operations.md) — export folders, providers, queue controls, cleanup, backup, and restore.

## Spec-Driven Development

Each milestone follows specification, clarification, technical planning, task breakdown, implementation, and verification. The specs distinguish proposed decisions, approved decisions, and measured results.

- [M0 — Media and Caption Feasibility](specs/m0-media-spike/01-spec.md) — separate feasibility spike
- [M1 — Manual Clipping](specs/m1-manual-clipping/01-spec.md) — Implemented
- [M2 — Transcript Import](specs/m2-transcript-import/01-spec.md) — Implemented
- [M2 — Transcript Candidate Ranking](specs/m2-transcript-ranking/01-spec.md) — Implemented

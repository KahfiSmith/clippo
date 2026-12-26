# MVP Completion

This is the original delivery plan. See the [current documentation](README.md) for the live feature set and operating instructions.

**Status** Integrated local build verified and ready for product-owner testing. The intended handoff is one runnable web application for product-owner testing after engineering verification of the remaining milestones.

## Starting Baseline

The starting web build covered local video import, preview, saved manual trim, and MP4 export. Transcript import supports SRT, WebVTT, and Clippo JSON, with version selection and cue seeking. These cover M1 and FR-04 of M2. Automatic suggestions, the full editor, caption rendering, reusable templates, batch export, and release hardening were the remaining work in this plan. [PRD release gates](../PRD.md#3-requirements-and-release-gates)

## Delivery Scope

| Milestone | Integrated behavior | Verification gate |
| --- | --- | --- |
| M2 — Analysis and review | Rank moments from the chosen transcript, expose reasons, and let the user preview, accept, or reject candidates. Add opt-in offline ASR and capability reporting for YouTube references within the PRD access rules. | Deterministic ranking, preserved results and edits on rerun, clear fallback when a provider or transcript is unavailable. |
| M3 — Editor | Edit crop, scale, position, overlays, layer order, aspect ratio, and timing in a dedicated workspace. Preserve original media and support undo, redo, and conflict-aware autosave. | Reload restores saved revisions. Concurrent edits, clip boundaries, and output framing behave predictably. |
| M4 — Captions and fonts | Bind captions to a transcript version, edit timing, and support all five word effects with managed font assets. | Compare browser frames with exported frames at caption transitions and across fonts. Verify caption edits and plain caption exports. |
| M5 — Templates and batch exports | Save, edit, copy, import, and export reusable templates. Preview and apply a template to several clips, then render independent MP4s. | Template edits preserve past applications. Batch apply checks all affected revisions. Exports identify their captured revision and can be retried independently. |
| M6 — Release hardening | Add job cancellation and recovery, storage diagnostics and safe cleanup, setup documentation, and release verification. | Verify restart and recovery, dependency capabilities, storage safety, baseline performance, and an end-to-end packaged build. |

## Decisions That Affect Multiple Milestones

- **Core workflow.** Start with a local prerecorded video and an imported transcript. A 50-minute podcast fixture represents the long-form path. When the transcript is unavailable, manual clipping remains available. Offline ASR is opt-in. YouTube reference, replay, and caption capabilities are reported independently, with explicit reasons where access is unavailable.
- **Editor and render data.** Store server-validated immutable editor revisions. Keep transcript timestamps in source time and overlays in clip time. Preview uses the existing proxy. Each export captures a revision and uses the managed original and referenced assets.
- **Caption rendering.** Use the M0 Canvas and FFmpeg/libass spike as the starting point. Measure the agreed parity thresholds on production fixtures. If the two paths cannot meet the tolerance consistently, use a shared renderer for the caption layer while preserving the five effects.
- **Template application.** Store reusable layout, style, and asset references. Preserve the target clip's trim and transcript corrections. Apply a versioned snapshot in one transaction and queue each render separately.
- **Reliability.** Extend the existing SQLite worker and lease model. Protect originals and referenced assets. Expose recovery and cleanup operations through explicit local controls.
- **Git workflow.** Keep each feature on its own branch with commits grouped by review and rollback boundary. Integrate the dependent branches locally into a single build for automated regression checks and the final handoff.

## Handoff Gate

Exercise the packaged web app from a clean database and verify upgrading an existing one. The primary Playwright workflow imports a long-form fixture and transcript, reviews candidates, edits a clip, applies a template, and downloads multiple exports. FFprobe and decoded frame checks verify playability, aspect ratio, audio sync, and caption output. Additional tests cover failures, revision conflicts, cancellation, restart, and storage recovery.

Use a synthetic 50-minute timeline for repeatable benchmarks and an authorized recording and transcript when available for editorial evaluation. Record measured runtime and known limits. Provide one local build, one setup command, and linked verification evidence for the product owner's first manual test.

See [MVP evidence](mvp-evidence.md) for measured results and provider limits.

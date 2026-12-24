# 01 — M0 Specification

**Status** Draft.

## Goal

Measure trim accuracy and compare caption rendering in the browser and libass before building the editor.

## Scope

- A 20-second synthetic fixture with visual timecode, an audio marker, and timestamped Indonesian and English captions.
- A CLI trim that exports vertical 9:16 H.264/AAC MP4.
- A local browser preview for static captions, active-word highlight, word pop, word reveal, and highlight box.
- A separate replay feasibility assessment using authorized sources and permitted access where available. Import, persistence, job queues, and product UI start in later milestones.

## Acceptance Criteria

- [ ] The MP4 plays and decodes, and its dimensions have a 9:16 aspect ratio.
- [ ] The first and last frames match the requested trim boundaries within one frame.
- [ ] The measured audio marker offset is within the larger of 100 ms and two frames, as proposed in the PRD.
- [ ] Compare each effect around word transitions and after seeking. Record the maximum timing and text bounding box differences against the proposed limits of one frame and four pixels.
- [ ] Record the replay method assessed, which samples were available for authorized testing, and why replay was unavailable where applicable.

## Implementation Documents

[Clarifications](02-clarify.md) · [Technical Plan](03-plan.md) · [Tasks](04-tasks.md) · [Evidence](05-evidence.md)

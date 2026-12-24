# 02 — M2 Transcript Import Clarifications

| Decision | Behavior |
| --- | --- |
| Time origin | Segment and word times are absolute milliseconds on the source timeline. |
| Timing labels | Supplied preserves the input's timing. Estimated divides a caption span among whitespace-delimited tokens. Mixed means the file contains both. Supplied timing is a statement about provenance. |
| WebVTT inline markers | Single-word intervals bounded by cue or inline timestamps keep those times. When a marker splits a token, use its surrounding boundaries and mark that token's timing as estimated. |
| Overlaps | Preserve overlapping cues and display a warning. Supplied word intervals must be ordered within their cue. |
| Language | The uploader can specify an optional language tag. The API stores a case-normalized value for display and import identity. |
| Version selection | The latest import is shown on opening a project. The user can switch to an earlier version. Reimporting identical bytes for the same source, format, language, and parser version reuses the first import receipt. |
| UI | Click a cue to seek the source preview. Expand its words to read individual start and end timestamps and timing labels. |

Use UTF-8 for all three formats, including SRT files exported by software that can also write legacy encodings. If an input cue extends past the source duration, correct the input and upload again.

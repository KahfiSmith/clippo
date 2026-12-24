# 02 — M0 Clarifications

| Decision | Proposal | Status |
| --- | --- | --- |
| Initial scope | Run the M0 spike before building M1 | Pending approval |
| Render paths | Compare browser Canvas preview with FFmpeg/libass export | Pending approval and measurement |
| Parity outside tolerance | Record the measurements to inform the renderer decision | Pending results |
| Replay test | Use a local fixture for rendering and assess replay separately when authorized samples are available | Pending sample availability |

Fixture coverage includes the start and end of the trim, gaps between words, changes of the active word, and seeking. Preview and export should load the same font file so the comparison can isolate renderer differences.

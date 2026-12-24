# 02 — M1 Clarifications

| Topic | Implementation choice |
| --- | --- |
| Upload transport | Stream a single binary body with a known length. This avoids a second multipart spool copy for large imports. |
| Supported source | Start with local MP4 and the MOV-family parser. Bound source size to 8 GiB and duration to four hours. |
| Preview and render | Generate an H.264 proxy within 854 × 480. Export from the original at its aspect ratio with a maximum side of 1920 pixels. Preserve presentation cadence and include AAC only when source audio exists. |
| Trim range | Use source-relative milliseconds and a half-open interval. The smallest valid selection is 100 ms. |
| Clip state | Save explicitly and check the expected revision on edits and exports. A queued export stores the current trim and name. |
| Progress | Poll queued or running jobs and display stages reported by the worker. |
| Restart | Recover one expired job attempt. General orphan cleanup, cancellation, and storage management remain in M6. |

The M0 media spike remains an independent branch. M1 uses the same Python and FFmpeg baseline with an application-specific media pipeline.

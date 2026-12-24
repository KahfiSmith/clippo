# 03 — M0 Technical Plan

**Status** Proposed.

| Component | Approach |
| --- | --- |
| Fixture | Generate a 20-second video with visual timecode and an audio marker at a known timestamp. Store captions as words with source timestamps. |
| Python CLI | Trim the media, reset timestamps, apply a vertical crop, and produce a baseline MP4 plus one export for each of the five libass effects. |
| Browser preview | Play the fixture and draw captions on Canvas using documented geometry and timing rules. |
| Measurements | Compare frames at fixed timestamps. Use FFprobe, decoding, and fixture markers to check streams, dimensions, duration, trim boundaries, and audio sync. |
| Replay access | Record the method assessed and availability per sample when authorized access is available. |

Render to temporary files, set subprocess timeouts, and pass FFmpeg arguments as an array. Record the fixture font's source and license. Use the measured differences to decide whether libass meets the parity tolerance or needs an alternative evaluation.

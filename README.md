# Clippo

Clippo is a local-first web app for turning long videos into short clips. Start with a local MP4 or select time ranges from a YouTube video you have permission to use. Review moments, adjust the layout, and export clips individually or in batches.

## Run locally

Install Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node.js 22.17 or newer with pnpm 10, and FFmpeg with FFprobe, libx264, and the scale filter's `reset_sar` option. Direct YouTube exports also need `yt-dlp` on PATH.

| Mode | Command | Open |
| --- | --- | --- |
| Local app | `./scripts/dev.sh built` | <http://127.0.0.1:8765> |
| Development with Vite | `./scripts/dev.sh` | <http://127.0.0.1:5173> |

Both commands run directly on your machine and start the API on port 8765 and the media worker. They install locked dependencies and apply local migrations. Keep the terminal open. Press **Ctrl+C** to stop the launcher before switching modes or restarting after an update. Set `CLIPPO_STORAGE` to choose a different data directory.

Run `./scripts/install-launcher.sh` once from the checkout to install `clippo` in `~/.local/bin`. With that directory on your `PATH`, use `clippo` for development or `clippo built` for the local app from any directory. The installer keeps existing launchers. Pass a different bin directory as its only argument if needed.

## Use the Clipper workspace

### YouTube link

1. Paste a URL, choose an output ratio and crop, and select **Scan heatmap** for public Most Replayed moments. **Max clips** defaults to one result per scan. Choose **Custom start/end** to add a range manually. **Add moment** keeps the timestamps in the form so you can adjust them for another range.
2. In **Segments**, select the ranges you want. **Preview → Play segment** plays the selected range in an embedded YouTube player when the video allows embedding. The progress bar shows the segment duration, including any padding already in the range. **YouTube ↗** opens the original at the start time, and **Copy** copies the timestamp URL.
3. Enter a title, choose **Top**, **Center**, or **Bottom**, and use the **Subtitles** switch to turn captions on or off. New clips default to **Automatic · local Whisper** with the `medium` model when transcription is available and the source has audio. Subtitles use **Single Word Pop**, **Nunito Black**, and a **5 px** stroke at the **Bottom** of the frame. Open **Advanced styling** to change the model, adjust styling, or use an imported transcript.
4. Choose **Generate clips** to render the selected ranges. Clippo reuses saved segments that match the video and exact timestamps and downloads the others. Each segment can be up to 10 minutes. Use videos you have permission to use. In **Exports**, check job progress and select **Preview clip** to play the finished MP4 before downloading it.

The title and subtitle style previews update as you edit. The segment player previews the source timing. Automatic captions for a YouTube link transcribe the audio of each downloaded segment.

Use **×** next to a queued or running clip in the Clipper’s **Exports** list to cancel that clip. If Clippo is preparing automatic subtitles for a local MP4, **×** next to **Preparing clips…** cancels that generation before it queues an export.

Clipper adds `😭😭` immediately after a nonempty title with no space, as in `Podcast highlight😭😭`. If the title already ends in crying emoji, Clippo uses two. You can type other emoji directly into **Title text**. In the rendered MP4, `😭` uses a bundled glossy icon with blue tears. Common emoji such as `🔥` use the bundled Noto Emoji fallback in the title color. Both **Full width** and **Compact strip** support mixed text and emoji. Browser previews use the browser's emoji font.

When a rendered YouTube clip has automatic subtitles, choose **Edit subtitles** beside **Download MP4** in the Clipper, project details, or Exports. Select a line to jump to its timestamp, edit the words, and choose **Render again**. Text changes keep the original timing. Use **Edit word timing** for changes to individual start and end times. Clippo renders a new MP4 from the saved segment and transcription. The previous MP4 remains in Exports. If the subtitles are already correct, download the original export directly.

Use **Subtitle offset (ms)** when all subtitles are consistently early or late. Positive values show them later and negative values show them earlier. **Render again** applies the offset to a new MP4 from the saved segment.

YouTube exports made before subtitle editing was introduced need to be generated again once with automatic subtitles. Projects retain the downloaded segments used for subtitle editing until permanently deleted.

Clear a word's field to omit that word from the export. The other words keep their timestamps. Type into the field again to show the word.

### Local MP4 and shared styling

1. Import a recording, enter times as seconds or timecodes such as `23:48`, and select **Add moment**. Use **Preview → Play segment** to play just that range before selecting it for export.
2. Set the ratio and crop. **Auto framing** offers **Follow speaker** for mouth movement with audio activity and **Follow person** for visual motion. **Center**, **Left**, and **Right** set the fallback anchor when tracking is on and the fixed crop when it is off. Split layouts keep the gameplay and facecam framing fixed.
3. Enter **Title text** and choose a position. New overlays default to **Lower**, **Full width**, **50% background opacity**, and **30 px** text. **Full width** centers off-white text (`#EEEEEE`) on a translucent black band across the frame. The exported band uses Aileron Regular with a slight stroke for a medium weight. **Lower** centers this band 67.5% of the way down the frame. Open **Advanced styling** to switch to **Compact strip** or adjust size and opacity. **Use lower strip** restores the default position and opacity.
4. Turn on **Subtitles** and choose a position. Under **Advanced styling**, select **Automatic · local Whisper** or a timed transcript in **Subtitle source**. Use **Transcript tools** to import transcripts. **Advanced styling** also includes font size, stroke, colors, and opacity. **Animotion** uses Fredoka Bold and terracotta word pops. **Typewriter** reveals letters progressively. **Single Word Pop** shows one horizontally centered word at a time and briefly scales it up.
5. Select **Generate clips**, then use **Exports** to review and download the results. Set **Settings → Export folder** to save copies to a local directory.

Clippo ships Fredoka Bold, Nunito Black, Montserrat Bold and ExtraBold, Plus Jakarta Sans Bold and ExtraBold, Roboto Bold and Black, and Public Sans Regular and Medium. Add a `.ttf` or `.otf` to `apps/backend/clippo/fonts/` and reload to make it available in the Clipper. The clip editor also offers **Upload font** for managed fonts. [Local Operations](docs/operations.md#fonts)

Clippo names new projects from the video ID or filename. Open **Projects** to revisit or rename them.

## Optional providers

For automatic subtitles, `./scripts/dev.sh` installs the locked `faster-whisper` extra. Choose a Whisper model (`tiny`, `base`, `small`, `medium`, or `large-v3`) in the Clipper workspace. In **Advanced styling → Whisper language**, choose **Bahasa Indonesia** for predominantly Indonesian speech or use **Auto-detect**. Clippo preserves the audio timing of the video when preparing the transcription. Generate clips again to get a fresh transcript for an existing export. Faster Whisper downloads the selected model into the local Hugging Face cache on first use. To transcribe offline, set `CLIPPO_ASR_MODEL` to a pre-downloaded CTranslate2 model directory containing `model.bin`, `tokenizer.json`, and `config.json`, then select that local model. [Faster Whisper documentation](https://github.com/SYSTRAN/faster-whisper)

Follow speaker and Follow person use the YuNet face detector. Clippo caches the model in the storage directory, and `CLIPPO_YUNET_MODEL` can point to a local ONNX file for offline use.

Set `CLIPPO_YOUTUBE_API_KEY` if you use the optional reference metadata endpoint, `POST /api/v1/references/youtube`. [YouTube Data API videos resource](https://developers.google.com/youtube/data/reference/rest/v3/videos)

## Verification and recovery

Run `./scripts/verify.sh` to check the OpenAPI client, build the frontend, and run the backend and packaged browser suite. The browser tests use Chrome or Chromium.

Use [the local operations guide](docs/operations.md) for queue controls, cleanup, and backup. See [documentation](docs/README.md), the [completion plan](docs/mvp-completion.md), and the [full PRD](PRD.md).

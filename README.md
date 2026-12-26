# Clippo

Clippo is a local-first web app for turning prerecorded videos into editable short clips. Import an authorized recording and transcript, review suggested moments, edit the layout and captions, and export clips individually or in batches.

## Run locally

Install Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node.js 22.17 or newer with pnpm 10, and FFmpeg with FFprobe, libx264, and the scale filter's `reset_sar` option. The tested environment is in the [MVP evidence](docs/mvp-evidence.md).

```sh
./scripts/dev.sh built
```

Open <http://127.0.0.1:8765>. The launcher installs locked dependencies, applies migrations, and starts the loopback API and media worker. Use `./scripts/dev.sh` for the Vite development server. Set `CLIPPO_STORAGE` to choose a different local data directory.

## Use the Clipper workspace

The home page starts in **YouTube link** mode. Paste a link, choose a ratio, and select **Scan heatmap** to find public Most Replayed moments. Clip length, padding, and the maximum number of moments control the search. Use **Custom start/end** to choose a timestamp when the video has no heatmap. **Watch** opens the original video, and **Copy** copies a timestamp link.

With `yt-dlp` on your PATH, select ranges and choose **Generate clips** to download and render those segments. Use videos you have permission to use. Open **Exports** to track the jobs and download the MP4s. Each YouTube segment can be up to 10 minutes.

Switch to **Local MP4** to import a recording. Enter start and end times as seconds or a timecode such as `23:48`, optionally add padding, and select **Add moment**. Set the output ratio, crop, title, and subtitle settings, then choose **Generate clips**. Whisper can produce automatic subtitles. Projects also accept timed transcript imports under **Transcript tools**.

In **Subtitle styling**, choose **Animotion** to start with Fredoka Bold, cream text, a dark offset outline, and terracotta word pops. Nunito Black is also included. The swatch updates as you change the font, size, stroke, or colors. Enable a subtitle source to render captions in the clip. Use **Upload font** for your own TTF or OTF files.

Clippo names new records from the video ID or local filename. Open **Projects** to revisit or rename them.

Use **Auto framing** to reframe a landscape source during export. **Follow speaker** estimates who is speaking from mouth movement and audio activity. **Follow person** starts with the largest visible face in the shot, then follows that person using visual motion and can keep moving through a brief missed detection. Choose **Center**, **Left**, or **Right** as the fallback while auto framing is on, or as a fixed crop while it is off. The split layouts keep the gameplay and facecam framing fixed.

New titles use a **Compact strip** sized to the text, with room for two lines. Open **Title overlay** to change the size and opacity, choose **Full width**, or use the center strip shortcut. The clip editor also exposes text size and background shape.

Use **Settings → Export folder** to save a copy of finished clips to a folder on this machine. Set an absolute path and choose whether Clippo saves each completed clip automatically.

## Optional providers

For automatic subtitles, `./scripts/dev.sh` installs the locked `faster-whisper` extra. Choose a Whisper model (`tiny`, `base`, `small`, `medium`, or `large-v3`) in the Clipper workspace. Faster Whisper auto-detects the language and downloads the selected model into the local Hugging Face cache on first use. To transcribe offline, set `CLIPPO_ASR_MODEL` to a pre-downloaded CTranslate2 model directory containing `model.bin`, `tokenizer.json`, and `config.json`, then select that local model. [Faster Whisper documentation](https://github.com/SYSTRAN/faster-whisper)

Follow speaker uses the YuNet model. Clippo caches the model in the storage directory, and `CLIPPO_YUNET_MODEL` can point to a local ONNX file for offline use.

Set `CLIPPO_YOUTUBE_API_KEY` if you use the optional reference metadata endpoint, `POST /api/v1/references/youtube`. [YouTube Data API videos resource](https://developers.google.com/youtube/data/reference/rest/v3/videos)

## Verification and recovery

Run `./scripts/verify.sh` to check the OpenAPI client, build the frontend, and run the backend and packaged browser suite. The browser tests use Chrome or Chromium.

Use [the local operations guide](docs/operations.md) for queue controls, cleanup, and backup. See [documentation](docs/README.md), the [completion plan](docs/mvp-completion.md), and the [full PRD](PRD.md).

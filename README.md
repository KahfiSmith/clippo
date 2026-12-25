# Clippo

Clippo is a local-first web app for turning prerecorded videos into editable short clips. Import an authorized recording and transcript, review suggested moments, edit the layout and captions, and export clips individually or in batches.

## Run locally

Install Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node.js 22.17 or newer with pnpm 10, and FFmpeg with FFprobe, libx264, and the scale filter's `reset_sar` option. The tested environment is in the [MVP evidence](docs/mvp-evidence.md).

```sh
./scripts/dev.sh built
```

Open <http://127.0.0.1:8765>. The launcher installs locked dependencies, applies migrations, and starts the loopback API and media worker. Use `./scripts/dev.sh` for the Vite development server. Set `CLIPPO_STORAGE` to choose a different local data directory.

## Use the Clipper workspace

The home page starts in **YouTube link** mode. Paste a link, choose a ratio, and select **Scan heatmap** to find Most Replayed moments. Ratio sets the on-page framing guide. Clip length, padding, and the maximum number of moments control the search. Choose **Custom start/end** for a manual timestamp. Use **Watch** to open the original YouTube video or **Copy** to share a timestamp link.

Switch to **Local MP4** to import a recording and make a clip. Enter its start and end times in seconds, optionally add padding, and select **Add moment**. Set the output ratio, crop, title and subtitle settings, then choose **Generate clips**. The workspace shows export progress and lets you play or download the render. A configured local Whisper model can produce automatic subtitles, and timed transcripts can be imported under **Transcript tools**.

Clippo names new records from the video ID or local filename. Open **Projects** to revisit or rename them.

Use **Follow speaker** to reframe a landscape source around the visible speaker during export. The tracker estimates who is speaking from mouth movement and audio activity. Choose **Center**, **Left**, or **Right** as the fallback while tracking is on, or as a fixed crop while it is off. The split layouts keep the gameplay and facecam framing fixed.

## Optional providers

For automatic subtitles, `./scripts/dev.sh` installs the locked `faster-whisper` extra. Choose a Whisper model (`tiny`, `base`, `small`, `medium`, or `large-v3`) in the Clipper workspace; Faster Whisper auto-detects the language and downloads the selected model into the local Hugging Face cache on first use. To run strictly offline with a pre-downloaded CTranslate2 model directory (containing `model.bin`, `tokenizer.json`, and `config.json`), set `CLIPPO_ASR_MODEL` before starting the launcher. [Faster Whisper documentation](https://github.com/SYSTRAN/faster-whisper)

Set `CLIPPO_YOUTUBE_API_KEY` if you use the optional reference metadata endpoint, `POST /api/v1/references/youtube`. [YouTube Data API videos resource](https://developers.google.com/youtube/data/reference/rest/v3/videos)

## Verification and recovery

Run `./scripts/verify.sh` to check the OpenAPI client, build the frontend, and run the backend and packaged browser suite. The browser tests use Chrome or Chromium.

Use [the local operations guide](docs/operations.md) for queue controls, cleanup, and backup. See [documentation](docs/README.md), the [completion plan](docs/mvp-completion.md), and the [full PRD](PRD.md).

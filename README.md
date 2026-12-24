# Clippo

Clippo is a local-first web app for turning prerecorded videos into editable short clips. Import an authorized recording and transcript, review suggested moments, edit the layout and captions, and export clips individually or in batches.

## Run locally

Install Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node.js 22.17 or newer with pnpm 10, and FFmpeg with FFprobe, libx264, and the scale filter's `reset_sar` option. The tested environment is in the [MVP evidence](docs/mvp-evidence.md).

```sh
./scripts/dev.sh built
```

Open <http://127.0.0.1:8765>. The launcher installs locked dependencies, applies migrations, and starts the loopback API and media worker. Use `./scripts/dev.sh` for the Vite development server. Set `CLIPPO_STORAGE` to choose a different local data directory.

## First test

1. Create a project and import an authorized MP4.
2. Import an SRT, WebVTT, or Clippo JSON transcript. Open **Suggested clips**, choose the transcript, and select **Find clips**.
3. Play and accept candidates. Open a saved clip's editor to drag trim handles and layers, set framing, and choose a caption effect.
4. Save a reusable template from the editor. Select multiple clips on the project page, preview and apply the template, then select **Export selected**.
5. Open **Exports** to track jobs and download completed files.

## Optional providers

For offline ASR, set `CLIPPO_ASR_MODEL` to a local Faster Whisper model directory with its tokenizer and config files. Restart the launcher to install the optional dependency. The transcript panel exposes transcription when the model is available. [Faster Whisper documentation](https://github.com/SYSTRAN/faster-whisper)

Set `CLIPPO_YOUTUBE_API_KEY` only if you want to look up reference metadata. The local recording and transcript remain the inputs to clipping. The reference inspector reports replay as unavailable for the configured provider. [YouTube Data API videos resource](https://developers.google.com/youtube/data/reference/rest/v3/videos)

## Verification and recovery

Run `./scripts/verify.sh` to check the OpenAPI client, build the frontend, and run the backend and packaged browser suite. The browser tests use Chrome or Chromium.

Use [the local operations guide](docs/operations.md) for queue controls, cleanup, and backup. See [documentation](docs/README.md), the [completion plan](docs/mvp-completion.md), and the [full PRD](PRD.md).

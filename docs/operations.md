# Local Operations

Use **Exports** to review job state and encoder progress and cancel active work or retry failed exports. Clipper and project details also offer **×** beside each queued or running clip. A running clip shows **Cancelling** until the worker stops. Output files publish only after successful verification and lease checks. Batch jobs have independent results.

Use **Settings** for dependency and disk diagnostics. Inspect cleanup candidates before removal. Cleanup handles eligible unreferenced proxy, export, and temporary MP4 files when the queue is idle. Cleanup preserves registered files and stored source copies. It can remove eligible orphan sources and thumbnails left by an interrupted explicit deletion.

## Starting and Restarting

The launcher starts one API and one worker. Use `./scripts/dev.sh built` at <http://127.0.0.1:8765> or `./scripts/dev.sh` at <http://127.0.0.1:5173>. The development frontend forwards API requests to port 8765. If a second launch reports `address already in use`, stop the existing Clippo launcher with **Ctrl+C** before starting the new one.

To apply updates, stop Clippo, update the checkout, then run the same launcher mode. The default data directory is `storage/` in the repository. Use the same `CLIPPO_STORAGE` value on restart if you configured a different directory.

## Exports and Providers

- **Settings → Export folder** accepts an absolute path writable by Clippo. Auto-save copies each newly completed render there. Use **Save to folder** in the Clipper for a finished clip, or **Download MP4** to save through the browser. Clippo keeps its managed render even when the optional copy fails.
- A heatmap scan can return no markers or be unavailable. Use a manual range in either case. Direct YouTube rendering requires `yt-dlp` and FFmpeg on PATH and a video you have permission to use. Clippo can reuse a valid local segment from a previous automatic-subtitle render for the same video and exact timestamps. A new download needs network access. Clippo checks that each downloaded file has readable video timing and dimensions, and tries an available HLS format once after a transfer or media validation failure. Check the export error for details about stream access, rate limits, network issues, or local tooling. Use **Retry** in **Exports** after resolving the problem.
- The launcher installs Faster Whisper. The first run with a named model may need network access. Set `CLIPPO_ASR_MODEL` to a local CTranslate2 model directory for preloaded transcription. Set `CLIPPO_YUNET_MODEL` to a local YuNet ONNX file for preloaded speaker tracking. A missing detector uses the selected fallback crop.

## Fonts

Clippo includes fonts from Fredoka, Nunito, Montserrat, Plus Jakarta Sans, Roboto, and Public Sans. The Clipper reads additional TTF and OTF fonts from `apps/backend/clippo/fonts/`. Copy a font into that folder and reload Clippo to refresh the picker. The clip editor can also upload a font into managed storage.

Exported titles use Pillow's bundled Aileron Regular. Full-width titles add a slight stroke to the letters to approximate medium weight. Title rendering uses the transparent `crying-face.png` asset for `😭` and a Noto Emoji font for other emoji. The icon is based on the project owner's visual reference. The emoji assets and the Noto license ship in `apps/backend/clippo/title_assets/`. [Noto Emoji](https://github.com/googlefonts/noto-emoji)

Portable template bundles reference Fredoka Bold and Nunito Black by their built-in IDs and include referenced fonts uploaded through the editor. Use those font sources for portable bundles. The storage backup includes uploaded library fonts. Back up custom files you add to the repository font folder separately.

## Projects and Trash

Rename projects from the project list. Moving a project to **Trash** keeps its media and allows restoration. Choose **Delete permanently** for one project. For multiple projects, use the project checkboxes or **Select all** and choose **Delete selected**. Review the project names and select **Confirm permanent deletion**. Clippo reports rejected deletions and files it could not remove. Clippo removes project revisions, analysis, transcripts, managed source copies, proxies, thumbnails, and exports. It keeps the video file originally selected on your device and shared library assets. Finish or cancel active project jobs before moving it to Trash.

The interface reports **Worker offline** when the local worker stops recording a heartbeat. Queued work becomes eligible again when the worker returns.

## Backup and Restore

Use a different directory for each backup. Run after active jobs finish.

```sh
uv run --locked --project apps/backend python -m clippo.backup create /path/to/clippo-backup
uv run --locked --project apps/backend python -m clippo.backup verify /path/to/clippo-backup
uv run --locked --project apps/backend python -m clippo.backup restore /path/to/clippo-backup --target /path/to/new-storage
CLIPPO_STORAGE=/path/to/new-storage ./scripts/dev.sh built
```

A backup contains the SQLite snapshot, registered media and library files, and a checksum manifest. Restore checks SQLite integrity and asset checksums. Existing storage directories require a different restore destination.

The external export folder and its destination preference are outside the backup. Configure the destination again after restoring, and back up external copies separately if needed.

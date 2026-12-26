# Local Operations

Use **Exports** to review job state and encoder progress and cancel active work or retry failed exports. Output files publish only after successful verification and lease checks. Batch jobs have independent results.

Use **Settings** for dependency and disk diagnostics. Inspect cleanup candidates before removal. Cleanup handles eligible unreferenced proxy, export, and temporary MP4 files when the queue is idle. Cleanup preserves registered files and stored source copies. It can remove eligible orphan sources and thumbnails left by an interrupted explicit deletion.

## YouTube Exports

Direct YouTube exports require yt-dlp on PATH and FFmpeg. Clippo tries an available HLS format once if the initial stream fails. Both attempts use the selected timestamps and share the same download time limit. If the export still fails, check its error for details about stream access, rate limits, network issues, or local tooling. After restarting the Clippo worker with a fix, retry the failed job from **Exports**.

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

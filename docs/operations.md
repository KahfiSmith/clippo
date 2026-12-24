# Local Operations

Use **Exports** to review job state and cancel active work or retry failed exports. Output files publish only after successful verification and lease checks. Batch jobs have independent results.

Use **Settings** for dependency and disk diagnostics. Inspect cleanup candidates before removal. Cleanup handles eligible unreferenced proxy, export, and temporary MP4 files when the queue is idle. Originals, registered assets, and database records stay in managed storage.

## Backup and Restore

Use a different directory for each backup. Run after active jobs finish.

```sh
uv run --locked --project apps/backend python -m clippo.backup create /path/to/clippo-backup
uv run --locked --project apps/backend python -m clippo.backup verify /path/to/clippo-backup
uv run --locked --project apps/backend python -m clippo.backup restore /path/to/clippo-backup --target /path/to/new-storage
CLIPPO_STORAGE=/path/to/new-storage ./scripts/dev.sh built
```

A backup contains the SQLite snapshot, registered media and library files, and a checksum manifest. Restore checks SQLite integrity and asset checksums. Existing storage directories require a different restore destination.

# 05 — M0 Evidence

## Environment Checks

| Check | Observed result |
| --- | --- |
| `ffmpeg -version` and `ffprobe -version` | Both report version 8.1.3 |
| `ffmpeg -hide_banner -filters` | The `ass` and `drawtext` filters are available |
| `python3 --version` | 3.14.10 |
| `google-chrome --version` | 158.0.8127.107 |
| `node --version`, `pnpm --version`, `uv --version` | v22.23.4, 10.32.1, and 0.10.12 |

## Milestone Verification

Trim accuracy, audio sync, caption parity, and replay availability are pending. The checks above establish the local tool baseline.

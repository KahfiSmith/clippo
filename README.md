# Clippo

Clippo is a local-first video clipper. The first web milestone imports a local source, generates a seekable preview, saves manual cuts, and exports H.264 MP4 from the original.

## Run locally

Install Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node.js 22 or newer with pnpm 10, and FFmpeg with FFprobe, libx264, and the scale filter's `reset_sar` option. The tested versions are recorded in the [M1 verification log](docs/specs/m1-manual-clipping/05-evidence.md).

```sh
./scripts/dev.sh
```

Open <http://127.0.0.1:5173>. To serve the built SvelteKit app directly from FastAPI, run `./scripts/dev.sh built` and open <http://127.0.0.1:8765>. Both commands install pinned dependencies, apply migrations, and start the separate media worker. Process video only from sources you have permission to use.

Projects, managed originals, proxies, and exports are stored in `storage/`. Set `CLIPPO_STORAGE` to use a different local directory. The runtime processes media locally.

Start with [docs](docs/README.md), the [manual clipping specification](docs/specs/m1-manual-clipping/01-spec.md), or the [full product blueprint](PRD.md).

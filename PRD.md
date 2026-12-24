# Clippo — Master Product Requirements & Technical Blueprint

**Version:** 2.0 | **Status:** Draft for brainstorming | **Date:** 24 December 2026

**Audience:** Product owner, solo developer, AI coding agent, engineering reviewer.

> Long videos. Short moments.

## 0. Document governance

Dokumen ini menggantikan PRD v1.0 dan mengikuti kedalaman master blueprint Crawlvara, bukan menyalin domain crawler-nya. Belum ada implementasi, benchmark, clearance merek atau validasi akses YouTube yang dilakukan oleh dokumen ini.

- DECIDED: Clippo, local-first, no paid AI API, hanya replay dan transcript sebagai sinyal ranking, word animation dan template di MVP.
- BASELINE: Python/FastAPI, SvelteKit, SQLite, FFmpeg, monorepo, single-user.
- PROPOSED: semua bobot, batas resource, desain API, schema, toleransi dan jadwal di bawah.
- OPEN: akses sumber YouTube, penggunaan model ASR lokal, pilihan renderer jika parity gagal, hardware aktual.
- FUTURE: SaaS, real-time live clipping, tracking wajah, multi-source editor, social publishing. Jangan implementasikan tanpa persetujuan.

P0 = wajib untuk release terkait; P1 = peningkatan setelah vertical slice; P2 = future. MVP adalah keseluruhan M1–M6, bukan seluruh fitur harus dibuat pada sprint pertama.

### Delta dari v1.0

1. Replay menjadi capability opsional; transcript-only dan manual mode eksplisit.
2. Kandidat dibuat dari dua jalur dan diranking setelah boundary adjustment.
3. Timeline menggunakan source time dan clip time terpisah; template tidak menyimpan transcript atau trim.
4. Render snapshot immutable, font asset identity, parity gate sebelum UI polish.
5. Durable job lease, atomic output, asset lifecycle dan crash recovery diperinci.
6. Engine spike dan fixture-based acceptance sebelum komitmen fitur URL-only.

## 1. Product baseline (retained and refined)

Bagian berikut mempertahankan scope dan keputusan v1.0 sebagai ringkasan. Jika ada konflik, spesifikasi rinci setelah bagian ini berlaku. Semua angka adalah baseline yang perlu diuji.
### 1. Vision
Turn authorized long-form videos into editable short clips using replay peaks and deterministic transcript scoring. No paid AI API, cloud service, account, or subscription required. Optional offline speech recognition is separate from the clipping algorithm.

### 2. Scope
MVP: local video import, authorized YouTube video and completed livestream ingestion where permitted, metadata, replay analysis when available, transcript import, optional offline transcription, automatic/manual clips, ranked candidates, timeline, crop, multiple aspect ratios, animated word captions, custom fonts, text/image overlays, reusable templates, batch apply/export, project persistence, job progress/cancellation, cleanup. Exclude audio-intensity analysis, scene detection, chat analysis, LLMs, live clipping, face tracking, multi-user, billing and cloud deployment.

### 3. Stack and architecture
SvelteKit + TypeScript (static client), Tailwind CSS, HTML5 Video + Canvas (preview); Python FastAPI, Pydantic, SQLAlchemy, Alembic, SQLite WAL, NumPy, SciPy, scikit-learn, optional Sastrawi, FFmpeg/FFprobe with libass. Optional faster-whisper CPU int8. yt-dlp is an experimental source adapter only where access and use are permitted; no guaranteed replay support. Separate Python worker process polls durable SQLite jobs. SSE for progress. Bind to loopback; serve frontend from same origin in packaged mode. No Redis, Go, PostgreSQL or Docker required. Use uv and pnpm; pin dependencies.

```text
clippo/
  apps/web/src/lib/{editor,timeline,canvas,subtitles,templates,api}/
  apps/backend/clippo/{api,domain,repositories,services,workers,engines}/
  apps/backend/clippo/engines/{ingestion,transcript,clipping,subtitles,rendering,templates}/
  packages/contracts/
  assets/{fonts,templates}/
  migrations/
  tests/{unit,integration,fixtures,e2e}/
  scripts/
  docs/
  storage/  # gitignored, configurable
```

### 4. UX and routes
`/`: recent projects, create project, active jobs. `/projects/new`: choose source, language, clip duration/count, scoring weights and optional template. `/projects/[id]`: source player, replay graph, ranked clip cards with timestamps and score breakdown; select, reject, regenerate, batch apply. `/editor/[clipId]`: preview center, tools left, properties right, timeline bottom; undo/redo, autosave, keyboard shortcuts, trim handles, crop/scale/position, subtitle editing and overlays. `/templates`: create, duplicate, edit, preview, import/export, delete. `/settings`: storage, fonts, optional model, worker concurrency. `/exports`: output files, progress, retry and open folder via safe local action.

### 5. Ingestion and transcript
Validate local file with ffprobe; store immutable source or managed copy, checksum, duration, dimensions, fps and audio metadata. Generate seekable 360p/480p proxy and thumbnails. YouTube URL may resolve metadata and replay data if available; require authorized source media via supported permitted import or local upload. Do not bypass access restrictions. Source adapter returns capabilities and explicit unavailable reasons. For completed livestreams use same pipeline; no live recording.

Transcript priority: user-imported word-timed JSON/VTT, available authorized captions, SRT/VTT, optional faster-whisper offline. Segment-only captions can estimate word times proportionally by token length; mark timing estimated and allow correction. Without transcript and without offline model, offer manual/replay-only clips; no automatic captions. Offline model download initially needs internet. Cache transcript by source checksum and settings. Use integer milliseconds and original source time throughout analysis.

### 6. Clipping algorithm
Only two signals: replay and transcript relevance. Defaults 60/40; configurable. Replay data: timestamped normalized intensity bins; validate bounds, resample onto uniform grid (e.g. 2 seconds), smooth with Gaussian sigma defined in seconds, use scipy.signal.find_peaks with configurable prominence and minimum separation. Handle flat/missing signals as unavailable. Do not confuse relative replay intensity with actual view counts.

Transcript: normalize Unicode, tokenize, optional language-specific stopwords/stemming, preserve original text and timestamps. Fit TF-IDF over transcript chunks, calculate cosine similarity to document/topic centroid (optionally user keywords). Score each candidate using topic relevance 30%, hook patterns 25%, boundary/completeness heuristics 25%, distinct informative token density 15%, non-filler score 5%. All components normalized to [0,1]. These are heuristic proxies, not semantic understanding. Avoid rewarding length alone. Configurable language dictionaries.

Candidate generation: create windows around replay peaks and transcript sentence starts; default duration 30–60s, allowed 15–180s, max clips 10. Snap to sentence/segment boundaries within duration limits, preserve peak where possible, avoid abrupt incomplete sentences. If no transcript, use replay-centered windows. Calculate replay score as 0.7*max intensity + 0.3*mean intensity within window. Final score = 100 * sum(available weight * signal score)/sum(available weight). If one signal unavailable use the other; if neither available offer manual mode. Rank after boundary adjustment. Greedy non-maximum suppression with temporal IoU threshold 0.35, configurable; cap count and minimum score (default 60), return fewer rather than padding. Persist score components, reason codes and algorithm version. No claim of virality.

```python
def score(replay, transcript, replay_weight=0.6):
    pairs = [(replay, replay_weight), (transcript, 1-replay_weight)]
    valid = [(s,w) for s,w in pairs if s is not None and w > 0]
    if not valid:
        available = [s for s,_ in pairs if s is not None]
        return 100*available[0] if available else None
    return 100*sum(s*w for s,w in valid)/sum(w for _,w in valid)
```

### 7. Editor model
Immutable source, clip in/out points, versioned editor document, output canvas, video layers, subtitle track, image/text layers, z-order and time ranges. Normalized positions, explicit pixel dimensions at output resolution, deterministic crop/fit (contain/cover), manual scale/translation. MVP supports multiple crop regions of same source for split screen, not arbitrary multi-source editing. Aspect ratios 9:16, 16:9, 1:1, 4:5. Proxy for playback, original for export. Keep clip-local overlay times and source-absolute transcript times explicit; translate at rendering. Autosave debounced with revision check; undo/redo in client. No re-encoding on edit.

### 8. Animated subtitles
Canonical word records: id, text, start_ms, end_ms, timing_quality. Group into lines by max words, measured width, punctuation and pause. Editable text, word timing, split/merge, offset, enable/disable. Font family/weight/size, fill, active fill, stroke, shadow, alignment, position, line spacing, case, max words. MVP effects: static, active-word highlight, pop, reveal, highlight box. Use current video time to select active word; do not use wall-clock for playback. Render with ASS events and override tags; use per-word positioned events or generated overlay for effects not faithfully supported by libass. Define animation timing and easing centrally; validate preview/export parity with golden frames. Font upload TTF/OTF, validate and use same font files in preview and export; respect font licenses. SRT/VTT exports contain text/timing, not animation.

### 9. Template engine
Template is versioned editor configuration, not rendered media. Built-ins: Podcast Bold, Minimal Clean, Viral Caption, Split Screen. User can create from scratch or save current clip as template, duplicate, edit, delete, import/export JSON plus optional asset bundle. Store canvas, video region layout, caption style, overlays, dynamic variables (channel_name, clip_title, username), asset references. Never store source-specific transcript or trim times in reusable template. Apply copies immutable snapshot into clip; keep clip-specific edits by explicit merge policy or confirm replacement. Batch apply supports selected/all clips, preview and per-clip override. Validate schema version and asset paths; missing assets reported, not silently replaced.

```json
{"schema_version":1,"name":"Podcast Bold","canvas":{"width":1080,"height":1920,"fps":30,"background":"#000000"},"video_layers":[{"source":"primary","fit":"cover","x":0.5,"y":0.5,"scale":1}],"subtitle":{"font_family":"Montserrat","font_size":72,"color":"#FFFFFF","active_color":"#FACC15","stroke_width":4,"animation":"word-pop","max_words_per_line":4,"x":0.5,"y":0.75},"overlays":[{"type":"text","text":"{{username}}","x":0.5,"y":0.92}]}
```

### 10. Rendering and exports
Snapshot editor revision at enqueue. FFmpeg filter graph: accurate trim, timestamp reset, scale/crop/pad, compose layers, subtitle burn-in, audio trim and encode. H.264/AAC MP4, yuv420p, faststart, 720p/1080p, default 30fps; CRF configurable. Software encoding default, hardware optional after capability probe. Use subprocess argument arrays, no shell interpolation; escape filter inputs and subtitle text. Write temp output then atomic rename on success. Batch export independent jobs; cancel kills process group and removes partial file. Keep originals and completed exports until explicit cleanup. Report disk usage and free-space preflight.

### 11. Data model
SQLite tables (UUID/text ids, timestamps, foreign keys): projects(id,name,status); sources(project_id,kind,uri,asset_id,duration_ms,metadata_json,checksum); assets(id,kind,relative_path,size,checksum); transcripts(source_id,language,provider,version); transcript_words(transcript_id,start_ms,end_ms,text,quality); replay_samples(source_id,start_ms,end_ms,intensity); candidates(source_id,start_ms,end_ms,score,components_json,algorithm_version); clips(project_id,candidate_id,start_ms,end_ms); editor_documents(clip_id,revision,schema_version,document_json); templates(id,name,version,document_json); jobs(id,type,status,payload_json,progress,attempts,lease_until,error); exports(clip_id,job_id,editor_revision,asset_id,status). Index jobs(status,created_at), words(transcript_id,start_ms), candidates(source_id,score). Media bytes outside DB. Transactions for apply template and enqueue.

### 12. API contract
Prefix /api/v1; JSON except upload/media/SSE. GET/POST /projects; GET/PATCH/DELETE /projects/{id}; POST /projects/{id}/sources (upload or URL metadata); POST /projects/{id}/analyze; GET /projects/{id}/candidates; POST /projects/{id}/clips; GET/PATCH /clips/{id}; GET/PUT /clips/{id}/editor (revision conflict 409); GET/POST /templates; GET/PATCH/DELETE /templates/{id}; POST /templates/{id}/apply (clip_ids, merge_policy, variables); POST /exports (clip_ids, resolution, format); GET /exports/{id}; GET /jobs/{id}; POST /jobs/{id}/cancel; POST /jobs/{id}/retry; GET /jobs/events (SSE); GET /assets/{id}/content (range support); GET/POST /fonts. Async endpoints return 202 and job_id. Errors: code, message, details, retryable. Validate all inputs; OpenAPI generates TS types.

### 13. Jobs and reliability
States queued -> running -> succeeded/failed/cancelled; running -> cancel_requested -> cancelled. Worker claims transactionally with lease and heartbeat; expired lease recovered with bounded retry. One heavy job at a time by default. Stage progress ingestion/proxy/transcript/analysis/render; progress monotonic per attempt, no fabricated percentages for unknown work. Cache reusable source artifacts. Restart resumes queued work; interrupted outputs cleaned. SSE reconnect plus polling fallback. Idempotency key for repeated enqueue. Structured local logs, no secrets.

### 14. Security and local operation
Loopback binding, same-origin requests, validate Origin/Host for mutations, no wildcard CORS. Restrict URL schemes/providers, block local/private targets and unsafe redirects in network ingestion. Prevent path traversal, enforce managed storage root, reject unsafe archives/fonts/media, run FFmpeg with limits and timeouts, avoid shell execution. No telemetry by default. Do not expose service publicly without authentication and security redesign. Respect copyright and platform terms; replay extraction is experimental and not a guaranteed feature.

### 15. Acceptance criteria
- Local authorized MP4 imports, survives restart, and can be trimmed/exported without internet after dependencies installed.
- Replay+transcript scoring deterministic for fixture; missing replay uses transcript only; missing both opens manual mode; no invalid timestamps or excessive overlaps.
- User can edit word timing and preview all five caption styles; exported frames match layout within documented tolerance.
- Custom font loads in both browser and renderer; missing font reports error.
- Save template, apply to multiple clips, modify template later without changing existing clips.
- Batch export creates independently playable files with correct duration/aspect ratio and synchronized audio.
- Cancel/retry/restart jobs without corrupting originals; low disk space and invalid input produce actionable errors.
- No paid AI API or mandatory cloud connection. Optional model is clearly opt-in.

### 16. Development sequence
1. Bootstrap monorepo, SQLite migrations, local API/worker, FFmpeg capability checks, fixture media.
2. Manual import, proxy, trim, export vertical slice; test timestamp accuracy.
3. Transcript providers, optional offline ASR, replay adapter feasibility spike, deterministic candidate scoring and ranking.
4. Editor canvas, timeline, autosave, crop and overlays.
5. Word subtitle grouping/timing, fonts, five animations, renderer parity tests.
6. Template CRUD/snapshot/batch apply and batch export.
7. Reliability, security, cleanup, benchmarks, local setup documentation.

### 17. Testing and performance
pytest for algorithms, schema, jobs; integration tests with short synthetic media and known caption timings; Playwright for editor/template workflow; FFprobe output validation and golden frames. Benchmark 30/60/120-minute authorized samples, record transcription real-time factor, export speed, peak RAM, disk and candidate acceptance rate. Suggested starting hardware 4+ CPU cores, 8 GB RAM minimum, 16 GB recommended, 20–100 GB free SSD; GPU optional. These are estimates, not measured requirements.

### 18. Open decisions and risks
Clippo name availability/trademark not checked. Replay extraction feasibility and platform-compliant source import must be validated before committing to URL-only workflow. Rule-based transcript scoring cannot reliably understand jokes or semantics. Word timing from segment captions is approximate. Browser/libass animation parity needs early prototype. Default weights, duration limits, threshold and hardware targets are proposals to tune with real clips. Future SaaS migration: storage interface, job repository and source providers are replaceable; add auth, tenant isolation, PostgreSQL and remote workers only when needed.

## 2. Product strategy and validation

### 2.1 Problem and positioning

Clipper manual menghabiskan waktu mencari momen, memotong video, menulis caption dan mengulang branding. Clippo mengurangi pekerjaan tersebut, tetapi tidak menjanjikan viralitas atau menggantikan penilaian editorial. Nilai utama: satu source, banyak kandidat, satu template, batch export.

| Persona | Job to be done | Success signal |
|---|---|---|
| Personal clipper | Menemukan momen dari podcast panjang | Kandidat layak edit tanpa menonton seluruh source |
| Streamer | Mengolah rekaman live milik sendiri | Waktu dari rekaman selesai ke clip pertama |
| Creator | Konsistensi caption dan branding | Template dipakai ulang tanpa perbaikan layout |
| Agency (future) | Batch produksi lintas klien | Throughput dan konsistensi output |

Referensi kategori: OpusClip/Vizard untuk automatic clipping, CapCut untuk editor, Subtitle Edit untuk koreksi timing. Ini bukan audit fitur kompetitor terkini. Jangan menyalin UI, merek, atau aset mereka. Validasi kebutuhan pribadi sebelum riset pasar atau monetisasi.

### 2.2 Metrics and experiment

- Candidate acceptance = jumlah kandidat dipilih / jumlah kandidat ditampilkan; catat source dan konfigurasi.
- Boundary correction = proporsi clip yang trim-nya perlu diperbaiki; catat besar koreksi median.
- Time-to-first-export = waktu dari import sampai MP4 playable, pisahkan waktu tunggu dan waktu aktif editing.
- Template reuse = jumlah clip yang memakai template tanpa koreksi style.
- Export success = output lolos FFprobe / export attempts; pisahkan cancel dan retry.
- Baseline experiment: 10 video authorized, variasi podcast, tutorial, gaming dan replay missing. Bandingkan manual selection, transcript-only, replay-only, dan hybrid dengan budget jumlah kandidat sama. Nilai blind oleh owner; jangan mengklaim hasil sebelum eksperimen.

## 3. Requirements and release gates

| ID | Phase | Requirement | Acceptance |
|---|---|---|---|
| FR-01 | M1 | Local file import | Validated media persists across restart |
| FR-02 | M1 | Manual trim | Exact requested boundaries within frame tolerance |
| FR-03 | M1 | Export MP4 | Playable video and synchronized audio |
| FR-04 | M2 | Transcript import | SRT/VTT/JSON parsed with timing quality |
| FR-05 | M2 | Offline ASR adapter | Opt-in, cached, no remote inference; gated by owner |
| FR-06 | M2 | YouTube metadata/replay adapter | Explicit capability and unavailable reason |
| FR-07 | M2 | Auto candidates | Deterministic ranking, no overlap beyond configured threshold |
| FR-08 | M2 | Candidate review | Accept/reject, reason and score breakdown |
| FR-09 | M3 | Layer editor | Crop, scale, position, z-order, aspect ratio |
| FR-10 | M3 | Autosave and undo | Revision conflict handled; reload restores saved state |
| FR-11 | M4 | Word captions | Highlight, pop, reveal, box, static |
| FR-12 | M4 | Timing correction | Edit word/segment, split/merge, offset |
| FR-13 | M4 | Font assets | Custom TTF/OTF, exact identity, missing asset error |
| FR-14 | M5 | Template CRUD | Create, duplicate, edit, delete, save from clip |
| FR-15 | M5 | Batch template apply | Immutable snapshot; preview affected fields |
| FR-16 | M5 | Batch export | Independent outcomes; retry failed only |
| FR-17 | M6 | Job recovery | Crash/restart does not corrupt assets |
| FR-18 | M6 | Storage management | Disk preflight, explicit cleanup, no silent original deletion |
| FR-19 | M6 | Local security | Loopback, origin checks, path confinement |
| FR-20 | M6 | Setup and diagnostics | Clean clone documented; dependency capability report |

Release gate M0: source feasibility and render parity spike. M1: manual end-to-end works. M2: ranking fixtures and fallback. M3–M4: editor and five effects tested. M5: template snapshot and batch exports. M6: restart, security, benchmark and owner signoff. YouTube adapter failure does not block local release but must be labeled unsupported; URL-only workflow is not promised.

## 4. UX specification

### 4.1 Project creation

1. Choose local file or supported YouTube reference; show rights/permission reminder.
2. Display source metadata, transcript availability, replay capability and disk estimate.
3. Choose manual/automatic mode, language, duration range, max count, optional keywords and template.
4. Show effective algorithm mode and weights; do not silently change mode.
5. Submit job and return project immediately. Progress panel shows stage, elapsed, cancel and actionable failure.

### 4.2 Candidate review

Source player with seekable timeline; replay graph only if data exists. Candidate card includes start/end, duration, excerpt, replay score, transcript score, reason codes and timing quality. Selecting card seeks source. Accept creates clip; reject records user feedback without deleting analysis. Regenerate creates new analysis run, not overwriting edited clips. No fabricated score for manual clip.

### 4.3 Editor workspace

```text
+---------------------------------------------------------------+
| Back | Clip name | Saved / Unsaved | Undo Redo | Export         |
+-----------+------------------------------+--------------------+
| Media     |                              | Inspector          |
| Layout    |      Output canvas           | Position / Scale   |
| Captions  |      Video + overlays        | Font / Color       |
| Text      |                              | Animation / Timing |
| Images    |      Play / Seek             | Layer controls     |
+-----------+------------------------------+--------------------+
| Timeline: source trim | caption blocks | overlays | playhead  |
+---------------------------------------------------------------+
```

Keyboard: Space playback outside input; arrows seek; Ctrl/Cmd+Z undo; Shift+Ctrl/Cmd+Z redo; Delete selected overlay only with focus outside input. Escape cancels drag. Keyboard-accessible numeric position/timing fields. Do not hijack browser shortcuts in text fields. Desktop-first; mobile review optional, mobile editor not P0.

### 4.4 Template manager and exports

Template grid shows thumbnail, aspect ratio, version and missing asset warning. Preview on sample or selected clip. Batch apply modal lists affected clips and replacement policy. Export queue shows snapshot revision, output resolution, progress, status and retry. Editing during export never changes running job. Empty, loading, partial, missing source, missing font, low disk, worker offline and conflict states must have distinct UI.

## 5. Architecture and module contracts

```mermaid
flowchart TD
  UI[SvelteKit editor] --> API[FastAPI loopback]
  API --> DB[(SQLite WAL)]
  API --> AS[Asset registry]
  DB --> W[Separate Python worker]
  W --> I[Ingestion providers]
  W --> T[Transcript providers]
  W --> C[Pure candidate engine]
  W --> R[Render planner]
  R --> F[FFmpeg and libass]
  I --> AS
  F --> AS
  W --> DB
  API --> UI
```

API owns validation and transactions; worker owns heavy orchestration; algorithms are pure functions over normalized inputs; renderer translates immutable editor snapshot to a bounded execution plan. Frontend never executes arbitrary shell or filesystem paths. Local filesystem accessed via asset IDs. No distributed service needed.

| Module | Input | Output | Forbidden dependency |
|---|---|---|---|
| ingestion | validated source request | media facts, asset IDs, capabilities | editor state |
| transcript | audio asset or caption file | normalized timed words | ranking persistence |
| replay | provider reference | timestamped bins or unavailable | editor |
| clipping | immutable signals/config | ranked candidates | network/DB |
| editor | document + command | validated new revision | FFmpeg process |
| template | template + clip context | resolved document | arbitrary code evaluation |
| render | snapshot + asset manifest | plan and output facts | mutable editor state |
| jobs | job IDs and payload | terminal status | direct UI coupling |

### 5.1 Repository layout

```text
clippo/
  apps/web/
    src/routes/{projects,editor,templates,exports,settings}/
    src/lib/{api,components,editor,timeline,preview,caption,template}/
  apps/backend/
    pyproject.toml
    clippo/
      api/{routes,errors,dependencies}/
      domain/{models,editor,contracts}/
      repositories/{sqlite,assets,jobs}/
      services/{projects,analysis,templates,exports}/
      engines/
        ingestion/{local,youtube,probe,proxy}.py
        transcript/{providers,normalize,alignment}.py
        clipping/{peaks,features,candidates,ranking,boundaries}.py
        subtitles/{grouping,layout,animation,ass}.py
        rendering/{planner,filters,executor,verify}.py
      workers/{runner,lease,handlers}.py
      config.py
    migrations/
  contracts/{openapi.yaml,editor.schema.json,template.schema.json}/
  assets/{fonts,templates}/
  tests/{fixtures,unit,integration,e2e,golden,benchmarks}/
  scripts/{dev,doctor,backup}/
  docs/{adr,runbooks}/
  AGENTS.md
  README.md
  PRD.md
```

Use one Python environment, pnpm workspace only if needed, lockfiles, generated TS API types. No speculative framework for monorepo. Root dev command starts API, worker and web; packaged static build served same origin by API. Dev proxy avoids wildcard CORS. Version dependencies after compatibility and license review.

## 6. Data model and persistence

```mermaid
erDiagram
  PROJECTS ||--o{ SOURCES : contains
  SOURCES ||--o{ TRANSCRIPTS : has
  TRANSCRIPTS ||--o{ WORDS : contains
  SOURCES ||--o{ ANALYSIS_RUNS : analyzed
  ANALYSIS_RUNS ||--o{ CANDIDATES : yields
  SOURCES ||--o{ CLIPS : cut
  CLIPS ||--o{ EDITOR_REVISIONS : saves
  TEMPLATES ||--o{ TEMPLATE_VERSIONS : versions
  CLIPS ||--o{ EXPORTS : renders
  JOBS ||--o| EXPORTS : executes
```

SQLite foreign_keys ON per connection, WAL, bounded busy_timeout, short transactions. UUID strings, UTC timestamps, integer milliseconds, JSON validated at application boundary. No video blobs in DB. Use explicit migration and backup before destructive change.

| Table | Fields and constraints |
|---|---|
| projects | id PK, name, created_at, updated_at, deletion_state |
| assets | id PK, kind, relative_path UNIQUE, sha256, bytes, mime, state, created_at |
| sources | id PK, project_id FK, asset_id FK nullable until import, kind, external_id, duration_ms > 0 when ready, metadata_json, capabilities_json |
| source_artifacts | source_id FK, asset_id FK, role, config_hash; unique source/role/config |
| transcripts | id PK, source_id FK, provider, language, version, quality, config_hash, status |
| words | id PK, transcript_id FK, ordinal, text, start_ms, end_ms, quality; unique transcript/ordinal; start < end |
| replay_samples | source_id FK, provider_version, ordinal, start_ms, end_ms, intensity; bounded 0..1 |
| analysis_runs | id PK, source_id FK, transcript_id nullable, config_json, algorithm_version, signal_manifest, state |
| candidates | id PK, run_id FK, start_ms, end_ms, score nullable, components_json, reasons_json, rank, review_state |
| clips | id PK, source_id FK, candidate_id nullable, name, current_revision, created_at |
| editor_revisions | clip_id FK, revision, schema_version, document_json, created_at; composite PK |
| templates | id PK, name, current_version, archived_at |
| template_versions | template_id FK, version, schema_version, document_json, created_at; composite PK |
| fonts | id PK, asset_id FK, family, style, weight, face_index, license_note |
| asset_refs | owner_kind, owner_id, asset_id FK, role; service-enforced owner integrity |
| jobs | id PK, kind, state, payload_json, idempotency_key, attempts, lease_token, lease_until, heartbeat_at, cancel_requested_at, progress_json, error_json |
| exports | id PK, clip_id FK, revision, job_id FK UNIQUE, settings_json, manifest_json, asset_id nullable, state |
| settings | key PK, value_json, updated_at |

Indexes: projects updated_at; sources project_id; words transcript_id/start_ms; candidates run_id/rank; jobs state/created_at and lease_until; exports clip_id/created_at; asset_refs asset_id. Enforce source/project consistency in service transaction. Revision history retention must preserve exported snapshots. Asset deletion uses mark-and-sweep with references and active-job protection; never cascade filesystem deletion from SQL alone.

## 7. API contract blueprint

Prefix /api/v1. JSON except upload, media and SSE. IDs opaque. 202 only after durable enqueue. 409 for revision or idempotency conflict; 422 invalid timing/schema; 413 upload too large; 507 disk insufficient; 503 worker unavailable when work cannot safely queue. Error envelope includes code, message, details, retryable and request_id. No stack trace or absolute private path.

| Method | Path | Contract |
|---|---|---|
| GET/POST | /projects | list/create |
| GET/PATCH/DELETE | /projects/{id} | read/rename/request cleanup |
| POST | /projects/{id}/sources/upload | multipart bounded streaming |
| POST | /projects/{id}/sources/reference | supported YouTube reference |
| GET | /sources/{id} | metadata and capabilities |
| POST | /sources/{id}/transcripts | import or opt-in ASR job |
| GET | /sources/{id}/transcripts | available versions |
| POST | /sources/{id}/analyses | enqueue immutable config |
| GET | /analyses/{id}/candidates | ranked paginated results |
| PATCH | /candidates/{id} | review state |
| POST | /sources/{id}/clips | manual or accepted candidate |
| GET/PUT | /clips/{id}/editor | document and expected revision |
| GET/POST | /templates | list/create |
| GET/PATCH/DELETE | /templates/{id} | read/new version/archive |
| POST | /templates/{id}/apply | batch apply with revision checks |
| POST | /exports | batch enqueue snapshots |
| GET | /exports/{id} | status and asset ID |
| GET | /jobs/{id} | status |
| POST | /jobs/{id}/cancel | request cancellation |
| POST | /jobs/{id}/retry | new attempt under policy |
| GET | /jobs/events | SSE with polling recovery |
| GET | /assets/{id}/content | validated range serving |
| GET/POST | /fonts | list/upload |
| GET/PATCH | /settings | validated local config |
| GET | /diagnostics | tool capabilities and disk |

Example analysis request:
```json
{"min_duration_ms":30000,"max_duration_ms":60000,"max_clips":10,"replay_weight":0.6,"min_score":60,"keywords":[],"transcript_id":"tr_example"}
```
Response 202:
```json
{"data":{"analysis_id":"an_example","job_id":"job_example","state":"queued"},"request_id":"req_example"}
```
Editor update uses {expected_revision, document}; server validates document, writes new revision atomically, returns revision. Conflict returns current revision; UI offers reload or explicit copy of unsaved edits. No last-write-wins silently. Idempotency key scoped by operation and canonical payload; same key different payload returns 409. SSE event includes job ID, attempt, sequence, stage, state, progress nullable; on reconnect fetch current state before applying newer events.

## 8. Ingestion and transcript contracts

Local import streams into staging, checks disk and size, probes with timeout, hashes, atomically moves to managed storage, commits asset. Do not trust extension. Managed copy default; linked file mode FUTURE because source may move/change. Support MP4/MOV/MKV only after decoder fixture tests; unsupported codec actionable error. Normalize rotation, sample aspect ratio and presentation timestamps. Reject corrupt or unsupported streams; audio absent is valid with caption limitation.

YouTube reference adapter accepts known video URL forms and extracts ID without arbitrary URL fetching. Metadata/replay/captions/media capabilities independent. Use only authorized, platform-permitted access; no bypass, credentials harvesting or private videos. If URL-only media import unavailable, request authorized local source. Match reference and local duration and user confirmation; mismatch disables replay/caption mapping unless verified alignment. Completed live recordings only; live status explicit.

| Capability | Status values |
|---|---|
| media | available, local_required, unsupported, denied, error |
| replay | available, missing, flat, invalid, unsupported, error |
| transcript | word_timed, segment_timed, missing, error |

Proxy: seekable 480p H.264/AAC, preserve presentation timeline, test mapping against original; VFR source uses presentation timestamps, not frame index. Thumbnails generated at bounded intervals. Cache by source hash + tool version + config. No repeated transcription for each clip.

Transcript priority: explicit user import, authorized available captions, optional offline ASR. SRT/VTT segment timestamps are not word timestamps. Estimate proportional token duration only when needed, label estimated; user can correct. Faster Whisper is a local AI model, not an API; opt-in download, CPU int8 baseline, model/license/hardware review. If owner declines all AI models, ASR disabled and transcript import required for automatic subtitles on sources without captions.

Canonical word record: {id, ordinal, text, start_ms, end_ms, timing_quality, segment_id}. Preserve punctuation and display text; separate normalized tokens for NLP. Sort by time, reject invalid ranges, handle overlapping speaker segments with deterministic grouping and warning; never silently invent precise timing. Transcript revisions immutable once referenced by analysis or export.

## 9. Automatic clipping algorithm specification

### 9.1 Inputs and normalization

Source duration D, replay bins optional, timed transcript optional, user config and algorithm version. No audio intensity, scene, chat, embeddings or LLM. Replay intensity relative, not view count. Validate finite values, sorted bins, positive widths and coverage. Missing bins are unknown, not zero. Flat series uninformative. Resample on 2-second grid using overlap-weighted values; smooth only contiguous valid runs with sigma 4 seconds; minimum peak distance 20 seconds, prominence 0.15 baseline. Handle boundary peaks explicitly. Record provider/version and coverage.

Transcript normalization: Unicode NFKC for analysis only, casefold, tokenization, language-specific stopwords, optional Indonesian stemming, filler dictionary. Preserve original. Build TF-IDF over sentence/segment chunks or fixed 30-second non-overlapping chunks; document centroid is mean normalized vectors. If vocabulary empty, topic feature unavailable. Optional keywords influence topic score via normalized keyword coverage, not hard filter unless user chooses it.

### 9.2 Candidate generation

- Replay path: for each peak p, propose windows of 30, 45, 60 seconds (clamped to configured range), placing peak at 35%, 50%, 65% of duration.
- Transcript path: use sentence/segment starts and a bounded sliding stride (e.g. 10 seconds); propose same durations. Include high-hook starts. Cap candidates e.g. 5000, deterministic subsampling with coverage warning.
- Snap start/end to nearest valid sentence boundaries within 5 seconds while respecting duration and peak containment; if impossible use valid original window with boundary warning. Clip bounds [0,D], no negative or zero duration. For source shorter than minimum, offer manual full-source clip, no silent relaxation.
- Deduplicate exact start/end before scoring. Recompute all features after snapping. Use half-open intervals [start,end).

### 9.3 Features and scoring

| Feature | Formula / heuristic | Weight within transcript |
|---|---|---:|
| Topic | cosine(candidate TF-IDF, centroid); optional keyword blend | .30 |
| Hook | versioned phrase patterns near first 5 seconds; bounded count | .25 |
| Completeness | sentence start/end evidence, dangling conjunction penalty | .25 |
| Density | distinct informative tokens per second, capped against reference | .15 |
| Non-filler | 1 - filler token fraction | .05 |

All features in [0,1], unavailable features excluded and remaining weights renormalized. Completeness is heuristic, not semantic judgment. Hook dictionary examples: ternyata, kenapa, masalahnya, yang paling penting; do not reward repeated phrase spam. Density cap proposed 2 distinct informative tokens/sec, tune by language. Topic relevance measures topical similarity, not entertainment quality.

Replay score R = .7 * maximum valid smoothed intensity + .3 * time-weighted mean in window. Require at least 70% valid window coverage (proposed), otherwise R unavailable. Transcript T requires usable text in window; distinguish silence/no words from missing transcript coverage. Final score S = 100 * weighted mean of available R and T, default weights .6/.4. Explicit single-signal mode uses available selected signal; if requested signal unavailable show fallback choice, not hidden override. No signal => no automatic ranking.

```python
# Pseudocode, not tested implementation
for window in deduplicate(snap(generate_windows(signals, config))):
    r = replay_score(window, replay)
    t = transcript_score(window, transcript)
    score = weighted_available_mean(r, t, config.weights)
    if score is not None and score >= config.threshold:
        candidates.append((window, score, r, t))
ranked = sorted(candidates, key=lambda c: (-c[1], c[0].start, c[0].end))
selected = []
for candidate in ranked:
    if all(temporal_iou(candidate, prior) <= config.max_iou for prior in selected):
        selected.append(candidate)
    if len(selected) >= config.max_clips:
        break
```

Temporal IoU = intersection duration / union duration. Default max .35; also suppress near-identical contained clips if intersection / shorter duration > .8. Use stable tie-break. Persist raw scores, availability, feature version, reasons and effective weights. Scores across different modes not directly comparable; label mode. Return fewer than requested rather than pad low quality.

### 9.4 Worked example

Replay .90, transcript .75 => 84/100. Missing replay => 75/100 transcript-only. Missing transcript => 90/100 replay-only, no captions. Both missing => manual. Candidate A [30,70), B [40,80) intersection 30, union 50, IoU .6; retain higher-ranked A. Candidate C [100,140) independent. All examples synthetic, not benchmark.

### 9.5 Edge cases and evaluation

| Case | Expected behavior |
|---|---|
| New video no replay | transcript-only label |
| Flat replay | unavailable, not fake peak |
| No transcript | replay-only or manual |
| Sparse transcript | missing coverage warning |
| Peak at end | clamp window and preserve peak |
| Repeated intro | overlap suppression and optional manual rejection |
| Mixed language | language fallback tokenizer; no invented translation |
| Short source | manual or explicit shorter duration |
| No candidate above threshold | empty state with adjust settings |
| Regenerate after editing | new run, preserve clips |

## 10. Editor, subtitle and rendering contracts

### 10.1 Canonical document

```json
{"schema_version":1,"source_id":"src_example","trim":{"start_ms":30000,"end_ms":70000},"canvas":{"width":1080,"height":1920,"fps":30,"background":"#000000"},"layers":[{"id":"video1","kind":"video","source":"primary","z":0,"rect":{"x":0,"y":0,"w":1,"h":1},"fit":"cover","scale":1,"anchor":{"x":0.5,"y":0.5}}],"captions":{"transcript_id":"tr_example","style":{"font_asset_id":"font_example","font_size_px":72,"animation":"word-pop","active_color":"#FACC15"},"overrides":[]}}
```

Source time = trim.start_ms + clip-local time. Overlay intervals clip-local, transcript source-absolute; convert exactly once. Canvas rect normalized top-left coordinates; font size and stroke in output pixels at reference canvas. Layer order stable z then ID. Cover scale = max(targetW/sourceW,targetH/sourceH); contain = min; apply user zoom and anchor, clip to target rect. Same source split screen allowed, independent crop regions, audio once. No arbitrary multi-source timeline in MVP.

Editor commands: trim, move, resize, set crop, add/remove layer, reorder, change style, correct caption, apply template. Validate each command; undo/redo bounded history in memory; drag commits one command on release. Autosave debounce 500ms proposed; flush before navigation/export, show unsaved state on failure. Server authoritative revision. Trim changes reproject caption visibility and clamp overlay ranges with warning, never alter source transcript.

### 10.2 Caption layout and timing

Group words by punctuation, pause > 500ms, max words 4–6, measured line width, max two lines. Respect explicit user line breaks. Long word fallback shrink within minimum or wrap; never silently clip. Active word if start <= t < end; gaps no active word. Use media currentTime and requestVideoFrameCallback where supported, not wall clock. Seek recalculates active word immediately. Clip boundary intersects word: show clipped duration and warning if cut mid-word.

| Effect | Render behavior |
|---|---|
| static | group visible during group interval |
| word-highlight | active word changes fill, stable layout |
| word-pop | active word scales 1 to 1.15 to 1 over first 160ms or word duration |
| word-reveal | words appear at start, remain until group ends |
| highlight-box | active word background rect with padding, stable layout |

Use fixed reserved word geometry to avoid line reflow during pop. Preview and export share timing/easing definition; ASS tags support some effects, positioned events or raster overlay fallback for unsupported effects. Font shaping/kerning differences are a known risk; spike Indonesian/English punctuation, bold and custom fonts. Do not claim exact parity until measured. Proposed tolerance: active word transition within one output frame, text bounding box within 4 output pixels on golden fixtures; if unmet choose single shared renderer or simplify implementation while preserving five effects. SRT/VTT export plain captions only.

Font asset identity by checksum, family/style/weight and face index. Browser FontFace loads managed asset, export uses same file in controlled fonts directory; no silent system font substitution. Bundle only licensed fonts; user responsible for rights to uploaded font. Validate size and parse in bounded process; unsupported fonts explicit error.

### 10.3 Template schema and application

Template stores canvas, relative video layout, caption style, overlays, asset references and allowlisted variable placeholders. No source ID, transcript, trim, job or absolute path. Variables username, channel_name, clip_title, episode; literal substitution only, escaped for renderer. Missing required variable blocks apply with field error. Template overlay timing can be whole clip or relative fraction; explicit schema distinguishes them.

Version immutable; edit creates new version. Apply snapshots resolved style into clip revision; future template edits do not mutate prior clips. Default replace layout/style/overlays while preserving trim, transcript corrections and clip title. Optional style-only merge. Batch preflight validates all assets and expected revisions; proposed all-or-nothing DB transaction for apply, independent export jobs after. Template import JSON or bounded ZIP bundle; reject traversal, symlink, excessive decompressed size and unsupported schema. Export includes manifest and licensed assets only with user approval.

### 10.4 Render plan and execution

1. Snapshot editor revision and referenced asset hashes; validate source exists and unchanged.
2. Resolve output size (1080x1920, 720x1280 etc.), fps, codec, pixel format and audio policy.
3. Accurate trim via decoded timestamps, reset PTS, normalize rotation/SAR, scale/crop/pad and compose layers.
4. Generate subtitle ASS and/or overlay assets from canonical layout, clip-local timing, escape text/filter syntax.
5. Trim audio once, reset timestamps, encode AAC; no audio track if source silent unless explicit policy.
6. Encode H.264 software baseline, yuv420p, faststart, CRF 20–23 proposed, 30fps default. Hardware encoder only after capability and quality test.
7. Write unique temporary output, FFprobe validate dimensions, duration, streams, decode smoke; atomic rename on same filesystem, commit asset and job terminal state.

No shell interpolation. Use argument arrays, controlled filenames, bounded filter graph and validated numbers. FFmpeg progress from machine-readable progress output, not guessed percent. Cancel terminates process group, escalates after grace period, removes partial output. Audio/video duration tolerance proposed max 100ms or two frames; verify sync using synthetic beep/frame fixtures. Output filename sanitized, collision-safe, never overwrite source. Render only on export, not each edit.

## 11. Durable jobs, storage and operations

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running
  queued --> cancelled
  running --> succeeded
  running --> failed
  running --> retry_wait
  retry_wait --> queued
  running --> cancel_requested
  cancel_requested --> cancelled
  retry_wait --> cancelled
```

Job kinds import, proxy, transcript, analyze, render, cleanup. Claim via short BEGIN IMMEDIATE transaction selecting eligible job and updating lease token; heartbeat every 5s, lease 30s proposed. Worker must fence completion by token; expired attempt cannot publish. Single heavy job default, separate API process. Dependencies persisted; never block worker waiting on queued child. Retry transient failures up to two times with backoff; invalid media, denied source, missing font, disk full require user action. Restart reconciles expired leases and orphan temp files; cancellation wins before publication transaction. Crash between rename and DB commit leaves orphan tracked by reconciliation; never mark success without verified asset.

Storage layout sources/, proxies/, transcripts/, thumbnails/, fonts/, templates/, exports/, temp/ under configurable managed root. Relative paths only, canonical resolution and symlink checks. Cache key includes source hash, settings and engine version. Originals and exports retained until explicit delete. Proxy/temp cleanup preview lists bytes and references; active jobs and referenced assets protected. Disk preflight estimates input copy + proxy + output + temporary overhead and reserve; stop safely on ENOSPC. Backup SQLite via online backup API or stopped consistent copy plus manifest and referenced assets; test restore before migrations. No automatic cloud backup.

## 12. Security and privacy

| Threat | Required control |
|---|---|
| Localhost request forgery / DNS rebinding | bind 127.0.0.1, validate Host and Origin, same-origin session nonce for mutations, no wildcard CORS |
| Arbitrary file read/write | asset IDs, managed root confinement, reject traversal/symlinks, no raw path endpoint |
| Malicious media/font | patched parsers, bounded subprocess, timeout/resource limits, no shell, least privilege |
| Network import SSRF | provider allowlist, validate redirects and resolved addresses, restrict egress; disable adapter if unsafe |
| Archive bomb | size/count/decompressed caps, reject symlinks and traversal |
| Stored XSS | escape transcript/title/variables, no raw HTML injection, CSP |
| Disk exhaustion | streaming caps, preflight, concurrency and cleanup |
| Copyright/platform violation | authorized sources only, no bypass, explicit capability limits |
| Privacy | no telemetry or remote inference by default; redact logs, local data deletion |

Local-only does not mean secure automatically. Do not expose API to LAN/public internet without separate auth and threat model. No secrets in repo; dependency pinning and license review including FFmpeg build, codecs, fonts and models before distribution. No legal clearance implied.

## 13. Performance, hardware and benchmark plan

Initial hardware hypothesis: 4 CPU cores/8GB RAM minimum candidate, 8 cores/16GB recommended, SSD 20–100GB free depending on workload; GPU optional. Actual user hardware unknown. One heavy job at a time; measure before increasing. Proxy playback independent of render; avoid decoding entire source into memory. Use bounded batches for transcript and candidate features.

Storage estimate GB decimal = duration seconds * bitrate Mbps / 8000. Example 60min at 5Mbps = 2.25GB source; 480p proxy at 1Mbps = .45GB; ten 45s clips at 8Mbps = .45GB; subtotal 3.15GB before temp/audio/cache. Reserve extra disk and measure actual VBR. No fixed 2x guarantee.

Benchmark matrix: 30/60/120min, 720p/1080p, CFR/VFR, audio/no audio, Indonesian/English, replay available/missing. Record CPU/GPU, RAM peak, disk high-water, import/proxy time, ASR real-time factor, candidate latency, export frames/sec, UI seek latency, cancellation latency, success and quality metrics. Proposed internal goals: API status p95 < 300ms under one render; preview seek < 500ms on proxy; no OOM; cancellation within 10s; no invalid output. Targets not measured. If hardware insufficient, lower proxy resolution, disable ASR, use CPU-friendly model or reduce concurrency; do not silently reduce export quality.

## 14. Testing and quality gates

| Test family | Cases | Gate |
|---|---|---|
| Algorithm unit | missing/flat replay, NaN, short source, overlap, tie, empty vocabulary | deterministic and bounded |
| Transcript | SRT/VTT malformed, estimated words, mixed language, overlap | quality labels and valid times |
| Media integration | rotation, VFR, silent, corrupt, long source | probe and export valid |
| Editor | trim mapping, undo, revision conflict, reload | no lost edits |
| Caption golden | five effects, seek, custom font, long word | parity tolerance recorded |
| Template | versioning, missing asset, variable escape, batch conflict | snapshot isolation |
| Job | crash, lease expiry, cancel, duplicate enqueue | no double publication |
| Security | traversal, malicious origin, archive caps, unsafe URL | denied safely |
| E2E | import -> analyze -> edit -> template -> batch export | playable outputs |
| Recovery | backup/restore, disk full, interrupted rename | no source loss |

Use pytest, controlled synthetic FFmpeg fixtures, Playwright, FFprobe and frame comparisons. Test with licensed/owned samples only. CI lint/typecheck, migrations, OpenAPI drift, dependency audit and tests. No claim of passing until commands run. Release requires all P0 acceptance, known limitations documented and owner review. If replay adapter fails, release local/transcript mode explicitly; if parity fails, resolve renderer before claiming animated subtitle MVP complete.

## 15. Roadmap and agent handoff

| Milestone | Deliverable | Exit gate |
|---|---|---|
| M0 | CLI spike: trim, word animation, replay capability | evidence and ADRs |
| M1 | Foundation + manual import/export | clean restart and playable clip |
| M2 | Transcript + ranking | deterministic fixtures and review |
| M3 | Editor | crop/timeline/autosave |
| M4 | Captions/fonts | five effects and parity |
| M5 | Templates/batch | immutable apply and independent exports |
| M6 | Hardening | security, recovery, benchmark, docs |

First task: create synthetic 20-second source with visible timecode and beep, timed caption fixture, render 9:16 trim and five effects using proposed FFmpeg/libass pipeline. Compare browser preview at fixed timestamps. Separately test authorized replay capability on a small set, recording unavailable reasons. No full dashboard before these spikes. Estimate only after hardware and spike results; previous 22–39 day estimate is not a commitment.

### Suggested AGENTS.md

- Read PRD and ADRs; DECIDED constraints cannot be changed silently.
- Implement one approved milestone, propose files, tests and acceptance first.
- No paid AI API, remote inference, audio/scene/chat scoring, cloud deployment or billing.
- Preserve source media, validate paths and inputs, use immutable revisions.
- Update contracts and migrations with API changes; generated files not manually edited.
- Run tests and report actual commands/results; never invent benchmark or provider capability.
- Do not bypass access restrictions, disable safety controls or install paid services.
- Flag open decisions, scope creep, dependency/license concerns and rollback plan.

### Brainstorming prompt

```text
Saya membangun Clippo, local-first automatic video clipper. Review master PRD ini sebagai senior Python/SvelteKit dan media engineer. Jangan coding dahulu. Ringkas keputusan, cari kontradiksi, evaluasi feasibility replay dan transcript-only, word animation parity, template model, SQLite job recovery dan hardware. Pertahankan no-paid-AI, dua sinyal ranking, local-first dan MVP animated subtitles/template. Ajukan maksimal 10 pertanyaan keputusan, usulkan ADR dan M0 spike dengan acceptance terukur. Bedakan fakta, hipotesis dan hasil benchmark. Verifikasi dokumentasi resmi dependency sebelum memilih versi. Setelah saya setujui, buat implementation plan milestone pertama saja.
```

## 16. Risks, ADR and future migration

| Risk | Impact | Treatment |
|---|---|---|
| Replay unavailable | high | optional provider, transcript fallback |
| YouTube import restrictions | high | authorized local source workflow |
| Weak NLP relevance | high | explainable features, human review, benchmark |
| Approximate word timing | high | quality labels, correction, optional ASR |
| Preview/export mismatch | high | early parity spike, shared specification |
| CPU/RAM/disk limits | high | proxy, bounded worker, preflight |
| Media parser exploit | high | isolation, patching, validation |
| Template missing assets | medium | manifest, immutable refs, preflight |
| Scope creep | high | release gates, no CapCut clone |
| Brand conflict | medium | name/domain/trademark verification before public release |

Open ADRs: ASR opt-in or disabled entirely; exact replay provider; ASS versus shared raster renderer; supported OS/packaging; font shaping library; storage limits; candidate thresholds; template bundle license policy. ADR format: context, options, evidence, decision, consequences, rollback, revisit trigger. Owner approves after spike.

Future SaaS only if demand and unit economics validated: add authentication/tenant isolation, PostgreSQL, object storage, remote workers, quotas and billing, independent security review. Do not implement now. Keep asset repository and job interfaces replaceable without speculative distributed infrastructure.

## 17. References for verification

These are documentation entry points for the agent to verify; not a claim of current version compatibility or live research in this revision.

- SvelteKit: https://svelte.dev/docs/kit
- FastAPI: https://fastapi.tiangolo.com/
- SQLite WAL: https://sqlite.org/wal.html
- SQLAlchemy: https://docs.sqlalchemy.org/
- FFmpeg: https://ffmpeg.org/ffmpeg.html and https://ffmpeg.org/ffmpeg-filters.html
- libass: https://github.com/libass/libass
- SciPy: https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.find_peaks.html
- scikit-learn: https://scikit-learn.org/stable/modules/feature_extraction.html
- Faster Whisper: https://github.com/SYSTRAN/faster-whisper
- yt-dlp: https://github.com/yt-dlp/yt-dlp (experimental capability; not official YouTube API)
- YouTube API policies: https://developers.google.com/youtube/terms/developer-policies
- WebVTT: https://www.w3.org/TR/webvtt1/
- OWASP: https://cheatsheetseries.owasp.org/

**End of Clippo master PRD v2.0.**

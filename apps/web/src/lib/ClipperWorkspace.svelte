<script lang="ts">
  import { page } from '$app/state';
  import { onMount, tick } from 'svelte';
  import { api, errorMessage, request, send, type ProjectDetail } from './api/client';
  import { jobLabel, timecode } from './format';
  import JobProgress from './JobProgress.svelte';
  import YouTubeGenerator from './YouTubeGenerator.svelte';

  let mode = $state<'youtube' | 'file'>('youtube');
  let url = $state('');
  let file = $state<File>();
  let fileInput = $state<HTMLInputElement>();
  let project = $state<ProjectDetail>();
  let projectId = $state<string>();
  let workspaceKey = $state(0);
  let busy = $state(false);
  let error = $state('');
  let saveMessage = $state('');
  let exportDir = $state<string | null>(null);
  let previewPane = $state<HTMLDetailsElement>();
  let active = false;
  let polling = false;

  const source = $derived(project?.source);
  const pendingStates = ['queued', 'running', 'cancel_requested'];
  const pendingImport = $derived(pendingStates.includes(source?.job?.state ?? ''));
  const pendingExport = $derived(project?.exports.some((item) => pendingStates.includes(item.job.state)));

  async function refresh() {
    const id = projectId;
    if (!id) return;
    const current = await api.project(id);
    if (active && id === projectId) project = current;
  }

  onMount(() => {
    active = true;
    if (page.url.searchParams.get('source') === 'local') changeMode('file');
    void request<{ export_dir: string | null }>('/settings/export-folder')
      .then((settings) => { if (active) exportDir = settings.export_dir; })
      .catch(() => {});
    const timer = setInterval(async () => {
      if (busy || polling || (!pendingImport && !pendingExport)) return;
      polling = true;
      try { await refresh(); }
      catch (cause) { if (active) error = errorMessage(cause); }
      finally { polling = false; }
    }, 1000);
    return () => { active = false; clearInterval(timer); };
  });

  function resetSource() {
    projectId = undefined;
    project = undefined;
    error = '';
    workspaceKey += 1;
  }

  function changeMode(next: 'youtube' | 'file') {
    if (next === mode || busy) return;
    mode = next;
    file = undefined;
    resetSource();
  }

  async function openSubtitleSettings() {
    changeMode('file');
    await tick();
    fileInput?.focus();
  }

  function changeUrl(value: string) {
    if (url.trim() !== value.trim() && projectId) resetSource();
    url = value;
  }

  async function prepareReference() {
    const reference = url.trim();
    if (!reference) throw new Error('Paste a YouTube URL to get started.');
    busy = true;
    error = '';
    try {
      projectId ??= (await api.createYouTubeProject(reference, '')).id;
      await refresh();
      const id = project?.source?.id;
      if (!id) throw new Error('The YouTube source could not be opened.');
      return id;
    } finally {
      busy = false;
    }
  }

  async function saveToFolder(exportId: string) {
    saveMessage = '';
    error = '';
    try {
      const result = await send<{ saved_path: string }>('POST', `/exports/${exportId}/save`, {});
      saveMessage = `Saved to ${result.saved_path}`;
    } catch (cause) {
      error = errorMessage(cause);
    }
  }

  async function upload(event: SubmitEvent) {
    event.preventDefault();
    const chosen = file;
    if (!chosen || busy || pendingImport) return;
    busy = true;
    error = '';
    try {
      const name = chosen.name.replace(/\.mp4$/i, '').trim().slice(0, 120) || 'Local video';
      projectId ??= (await api.createProject(name)).id;
      await api.upload(projectId, chosen);
      await refresh();
    } catch (cause) {
      if (!active) return;
      error = errorMessage(cause);
      await refresh().catch(() => {});
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head><title>Clipper · Clippo</title></svelte:head>

<div class={['clipper', { 'youtube-view': mode === 'youtube' }]}>
  <h1 class="sr-only">Clipper</h1>
  <section class="panel stack source-panel" aria-label="Video source">
    <div class="section-header">
      <h2>Video source</h2>
      <div class="source-switch" role="group" aria-label="Source type">
        <button class="button compact" aria-pressed={mode === 'youtube'} disabled={busy} onclick={() => changeMode('youtube')}>YouTube link</button>
        <button class="button compact" aria-pressed={mode === 'file'} disabled={busy} onclick={() => changeMode('file')}>Local MP4</button>
      </div>
    </div>

    {#if mode === 'youtube'}
      <label class="field">
        <span>YouTube URL</span>
        <input type="url" required form="clipper-scan" placeholder="https://www.youtube.com/watch?v=…" value={url} maxlength="500"
          autocorrect="off" autocapitalize="none" spellcheck="false" aria-describedby="clipper-url-help" disabled={busy}
          oninput={(event) => changeUrl(event.currentTarget.value)} />
        <span id="clipper-url-help" class="field-help">Paste a YouTube video or Shorts link to load its preview and Most Replayed moments.</span>
      </label>
    {:else if source?.proxy_id}
      <div class="section-header">
        <p><strong>{source.name}</strong> <span class="field-help">{timecode(source.metadata?.duration_ms ?? 0)}</span></p>
        <div class="actions">
          <a class="button compact" href="/projects/{projectId}">Project details</a>
          <button class="button compact" onclick={() => { file = undefined; resetSource(); }}>Change file</button>
        </div>
      </div>
    {:else}
      <form class="actions file-form" onsubmit={upload}>
        <label class="field">
          <span>Video file</span>
          <input type="file" accept=".mp4,video/mp4" bind:this={fileInput} disabled={busy || pendingImport}
            onchange={(event) => {
              const next = event.currentTarget.files?.[0];
              if (next && next !== file && projectId && source?.job?.state !== 'failed') resetSource();
              file = next;
            }} />
        </label>
        <button class="button primary" disabled={!file || busy || pendingImport}>{busy ? 'Uploading…' : 'Import video'}</button>
      </form>
      {#if pendingImport && source?.job}
        <p class="muted" role="status">{jobLabel(source.job)}</p>
        <JobProgress job={source.job} label="Proxy encoding progress" />
      {:else if source?.job?.error}
        <p class="notice error" role="alert">{source.job.error}</p>
      {/if}
    {/if}

    {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  </section>

  {#key workspaceKey}
    <YouTubeGenerator
      sourceId={source?.id} watchUrl={source?.youtube?.watch_url} localMode={mode === 'file'} workspace
      proxyUrl={source?.proxy_id ? api.asset(source.proxy_id) : undefined}
      mediaReady={!!source?.proxy_id} mediaDuration={source?.metadata?.duration_ms ?? 0}
      hasAudio={source?.metadata?.has_audio ?? false} sourcePending={mode === 'file' && (busy || pendingImport)}
      prepareReference={mode === 'youtube' ? prepareReference : undefined}
      onChooseLocal={openSubtitleSettings} onGenerated={refresh}
    />
  {/key}

  {#if source?.proxy_id}
    <details class="source-preview" bind:this={previewPane}>
      <summary>Source preview</summary>
      <!-- This is a user-supplied local recording. -->
      <!-- svelte-ignore a11y_media_has_caption -->
      <video controls preload="metadata" src={api.asset(source.proxy_id)}></video>
    </details>
  {/if}

  {#if project?.exports.length}
    <section class="panel stack outputs" aria-label="Exports">
      <div class="section-header"><h2>Exports</h2><a class="button compact" href="/projects/{project.id}">Project details</a></div>
      {#if saveMessage}<p class="notice" role="status">{saveMessage}</p>{/if}
      {#each project.exports as item (item.id)}
        <div class="section-header output">
          <div>
            <strong>{item.name}</strong>
            <small>{item.job.error ?? jobLabel(item.job)}</small>
            <JobProgress job={item.job} label="Render progress" />
          </div>
          {#if item.asset_id}
            <div class="actions">
              {#if exportDir}
                <button type="button" class="button compact" onclick={() => saveToFolder(item.id)}>Save to folder</button>
              {/if}
              <a class="button compact" href={api.asset(item.asset_id, true)} download>Download MP4</a>
            </div>
          {/if}
        </div>
        {#if item.asset_id}
          <details><summary>Preview clip</summary>
            <!-- The local render can include captions burned into the picture. -->
            <!-- svelte-ignore a11y_media_has_caption -->
            <video controls preload="none" src={api.asset(item.asset_id)}></video>
          </details>
        {/if}
      {/each}
    </section>
  {/if}
</div>

<style>
  .clipper { width: 100%; }
  .source-panel { border-bottom: 0; border-radius: .85rem .85rem 0 0; }
  .clipper :global(.generator) { border-radius: 0 0 .85rem .85rem; }
  .youtube-view .source-panel { background: #171424; border-color: #40354e; }
  .youtube-view :global(.reference-review .form-pane) { border-radius: 0 0 .85rem .85rem; }
  .source-switch { display: flex; flex-wrap: wrap; gap: .3rem; padding: .18rem; border: 1px solid var(--border); border-radius: .6rem; background: var(--field); }
  .source-switch button { border-color: transparent; background: transparent; color: var(--muted); }
  .source-switch button[aria-pressed='true'] { background: #362948; color: var(--accent); }
  .file-form { justify-content: start; align-items: end; }
  .file-form .field { flex: 1 1 13rem; }
  .source-preview { margin-bottom: .8rem; }
  .source-preview video, .outputs video { max-width: 100%; max-height: 65vh; }
  summary { cursor: pointer; padding-block: .4rem; }
  .output { padding-top: .45rem; border-top: 1px solid var(--border); }
</style>

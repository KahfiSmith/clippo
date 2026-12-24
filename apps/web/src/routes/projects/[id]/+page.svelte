<script lang="ts">
  import { onMount } from 'svelte';
  import { page } from '$app/state';
  import { api, errorMessage, type Clip, type ProjectDetail, type Transcript, type Trim } from '#lib/api/client.ts';
  import { jobLabel, timecode } from '#lib/format.ts';
  import JobProgress from '#lib/JobProgress.svelte';
  import BatchPanel from '#lib/BatchPanel.svelte';
  import CandidatePanel from '#lib/CandidatePanel.svelte';
  import TranscriptPanel from '#lib/TranscriptPanel.svelte';
  import YouTubeGenerator from '#lib/YouTubeGenerator.svelte';

  let project = $state<ProjectDetail>();
  let file = $state<File>();
  let generator: ReturnType<typeof YouTubeGenerator> | undefined = $state();
  let matchedReference = $state(false);
  let imported = $state<{sourceId: string; transcript: Transcript}>();
  let loadError = $state('');
  let actionError = $state('');
  let loading = $state(true);
  let busy = $state('');
  let selected = $state<Clip>();
  let name = $state('');
  let start = $state<number | undefined>();
  let end = $state<number | undefined>();
  let video = $state<HTMLVideoElement>();
  let manualPane = $state<HTMLDetailsElement>();
  let position = $state(0);
  let playEnd: number | undefined;
  let previewFrame = 0;
  let polling = false;
  let active = false;
  let loadedDuration = 0;

  const duration = $derived(project?.source?.metadata?.duration_ms ?? 0);
  const startMs = $derived(start === undefined ? undefined : Math.round(start * 1000));
  const endMs = $derived(end === undefined ? undefined : Math.round(end * 1000));
  const valid = $derived(
    !!name.trim() && startMs !== undefined && endMs !== undefined &&
    startMs >= 0 && endMs <= duration && endMs - startMs >= 100
  );
  const dirty = $derived(!selected || selected.name !== name.trim() ||
    selected.start_ms !== startMs || selected.end_ms !== endMs);
  const hasPending = $derived(
    ['queued', 'running', 'cancel_requested'].includes(project?.source?.job?.state ?? '') ||
    !!project?.exports.some((item) => ['queued', 'running', 'cancel_requested'].includes(item.job.state))
  );

  async function refresh() {
    try {
      const data = await api.project(page.params.id!);
      if (!active) return;
      project = data;
      loadError = '';
      const sourceDuration = data.source?.metadata?.duration_ms ?? 0;
      if (sourceDuration && loadedDuration !== sourceDuration) {
        loadedDuration = sourceDuration;
        loadTrim(data.clips[0]);
      }
    } catch (cause) {
      loadError = errorMessage(cause);
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    active = true;
    void refresh();
    const timer = setInterval(async () => {
      if (!hasPending || busy || polling) return;
      polling = true;
      try { await refresh(); } finally { polling = false; }
    }, 1000);
    return () => {
      active = false;
      clearInterval(timer);
      cancelAnimationFrame(previewFrame);
    };
  });

  async function reloadClip() {
    const id = selected?.id;
    await refresh();
    if (!loadError) {
      loadTrim(project?.clips.find((clip) => clip.id === id));
      actionError = '';
    }
  }

  async function selectSavedClip(id: string) {
    await refresh();
    const clip = project?.clips.find((item) => item.id === id);
    if (clip) { loadTrim(clip); seek(clip.start_ms); }
  }

  function loadTrim(clip?: Clip) {
    selected = clip;
    name = clip?.name ?? `Clip ${(project?.clips.length ?? 0) + 1}`;
    start = (clip?.start_ms ?? 0) / 1000;
    end = (clip?.end_ms ?? Math.min(30_000, loadedDuration)) / 1000;
  }

  async function perform(label: string, action: () => Promise<void>) {
    busy = label;
    actionError = '';
    try {
      await action();
      await refresh();
    } catch (cause) {
      actionError = errorMessage(cause);
    } finally {
      busy = '';
    }
  }

  function upload(event: SubmitEvent) {
    event.preventDefault();
    const chosen = file;
    if (!project || !chosen || busy) return;
    const id = project.id;
    void perform('upload', async () => {
      await api.upload(id, chosen, matchedReference);
      file = undefined;
      matchedReference = false;
    });
  }

  function save(event: SubmitEvent) {
    event.preventDefault();
    const source = project?.source;
    if (!source || busy || !valid || startMs === undefined || endMs === undefined) return;
    const trim: Trim = { name: name.trim(), start_ms: startMs, end_ms: endMs };
    void perform('save', async () => {
      loadTrim(selected ? await api.editClip(selected, trim) : await api.createClip(source.id, trim));
    });
  }

  function exportClip() {
    const clip = selected;
    if (clip && !dirty && !busy) {
      void perform('export', async () => { await api.exportClip(clip); });
    }
  }

  function seek(ms: number) {
    if (!video || video.readyState < 1) return;
    playEnd = undefined;
    cancelAnimationFrame(previewFrame);
    video.currentTime = Math.max(0, Math.min(ms, duration)) / 1000;
    position = Math.round(video.currentTime * 1000);
  }

  function seekTranscript(ms: number) {
    if (manualPane) manualPane.open = true;
    seek(ms);
  }

  function updatePosition() {
    if (!video) return;
    position = Math.round(video.currentTime * 1000);
    if (playEnd !== undefined && position >= playEnd) {
      video.pause();
      seek(playEnd);
    }
  }

  function trackPreview() {
    updatePosition();
    if (playEnd !== undefined && video && !video.paused) {
      previewFrame = requestAnimationFrame(trackPreview);
    }
  }

  async function playRange(first: number, last: number) {
    const player = video;
    if (!player || player.readyState < 1 || first >= last) return;
    seek(first);
    playEnd = last;
    try {
      await player.play();
      if (player === video && playEnd === last) {
        cancelAnimationFrame(previewFrame);
        previewFrame = requestAnimationFrame(trackPreview);
      }
    } catch (cause) {
      if (player === video && playEnd === last) {
        playEnd = undefined;
        actionError = errorMessage(cause);
      }
    }
  }

  function playSelection() {
    if (valid && startMs !== undefined && endMs !== undefined) void playRange(startMs, endMs);
  }

  function previewCandidate(first: number, last: number) {
    if (manualPane) manualPane.open = true;
    video?.scrollIntoView({ block: 'nearest' });
    void playRange(first, last);
  }
</script>

<svelte:head><title>{project?.name ?? 'Project'} · Clippo</title></svelte:head>

<a class="back-link" href="/">← Projects</a>
{#if loading}
  <p class="muted" role="status">Loading project…</p>
{:else if !project}
  <p class="notice error" role="alert">{loadError}</p>
  <button class="button" onclick={refresh}>Retry</button>
{:else}
  {const source = $derived(project.source)}
  {const watchUrl = $derived(source?.youtube?.watch_url)}
  {const job = $derived(source?.job)}
  {const canUpload = $derived(!job || job.state === 'failed' || (!!watchUrl && job.state === 'cancelled'))}

  <div class="page-heading">
    <h1>{project.name}</h1>
    {#if project.source?.metadata}
      <span class="source-facts">{project.source.metadata.width} × {project.source.metadata.height} <span>·</span> {timecode(duration)}</span>
    {/if}
  </div>
  {#if loadError}<p class="notice error" role="alert">{loadError} <button class="button compact" onclick={refresh}>Retry</button></p>{/if}
  {#if actionError}<p class="notice error" role="alert">{actionError} <button class="button compact" onclick={reloadClip}>Reload project</button></p>{/if}

  {#snippet uploadControls()}
    {#if canUpload}
      <form class={['stack', watchUrl ? 'inline-upload' : 'panel upload-panel']} onsubmit={upload}>
        {#if !watchUrl}<h2>Import a video</h2>{/if}
        <p class="muted">{watchUrl
          ? 'Use an MP4 of the same video with matching timing. Up to 8 GiB.'
          : 'Choose a local MP4 you have permission to use. Up to 8 GiB.'}</p>
        {#if job?.error}<p class="notice error" role="alert">{job.error}</p>{/if}
        <label class="field">
          <span>Video file</span>
          <input
            type="file" accept=".mp4,video/mp4" disabled={!!busy}
            onchange={(event) => { file = event.currentTarget.files?.[0]; }}
          />
        </label>
        {#if watchUrl}
          <label class="confirm">
            <input type="checkbox" bind:checked={matchedReference} required disabled={!!busy} />
            <span>I have permission to use this MP4 and it matches the YouTube video and its timing.</span>
          </label>
        {/if}
        <div class="actions">
          <button class="button primary" disabled={!file || !!busy || (!!watchUrl && !matchedReference)}>
            {busy ? 'Uploading…' : watchUrl ? 'Attach video' : 'Import video'}
          </button>
        </div>
      </form>
    {:else if source && job}
      <section class={watchUrl ? 'inline-upload stack' : 'panel empty-state'} aria-live="polite">
        {#if job.state !== 'cancelled'}<span class="spinner" aria-hidden="true"></span>{/if}
        <h2>{jobLabel(job)}</h2>
        <p class="muted">{source.name}</p>
        <JobProgress {job} label="Proxy encoding progress" />
      </section>
    {/if}
  {/snippet}

  {#if source && watchUrl}
    {#key source.id}
      <YouTubeGenerator
        bind:this={generator} sourceId={source.id} {watchUrl} mediaReady={!!source.proxy_id}
        mediaDuration={duration} hasAudio={source.metadata?.has_audio ?? false}
        transcript={imported?.sourceId === source.id ? imported.transcript : undefined} attachment={uploadControls}
        attachmentPending={!!job && !canUpload && !source.proxy_id} onGenerated={refresh}
      />
    {/key}
  {/if}

  {#snippet transcriptTools(sourceId: string, mediaReady: boolean)}
    {#key sourceId}
      <TranscriptPanel
        {sourceId} {watchUrl} {mediaReady} onSeek={seekTranscript}
        onImported={(transcript) => { imported = { sourceId, transcript }; }}
      />
      <CandidatePanel
        {sourceId} {watchUrl} {mediaReady}
        importedTranscript={imported?.sourceId === sourceId ? imported.transcript : undefined}
        onPreview={previewCandidate} onAccepted={selectSavedClip}
        onChoose={watchUrl ? (start, end) => generator?.addSuggestion(start, end) : undefined}
      />
    {/key}
  {/snippet}

  {#snippet manualTools(proxyId: string, sourceName: string, clips: Clip[])}
    <section class="panel workspace" aria-label="Source preview">
      <div class="section-header"><h2>Source preview</h2><span class="muted source-name" title={sourceName}>{sourceName}</span></div>
      <div class="monitor">
        <!-- The source is an offline file. Transcript cues are available in the panel. -->
        <!-- svelte-ignore a11y_media_has_caption -->
        <video src={api.asset(proxyId)} bind:this={video} ontimeupdate={updatePosition} controls preload="metadata"></video>
      </div>
      <div class="timeline">
        <label for="playhead">Playhead <span class="mono">{timecode(position)}</span></label>
        <input id="playhead" type="range" min="0" max={duration} value={position} oninput={(event) => seek(Number(event.currentTarget.value))} />
        <div class="timeline-labels mono"><span>00:00.000</span><span>{timecode(duration)}</span></div>
      </div>
    </section>

    <section class="panel stack trim-panel">
      <div class="section-header">
        <h2>{selected ? 'Edit clip' : 'New clip'}</h2>
        {#if selected}<div class="actions"><a class="button compact" href="/editor/{selected.id}">Open editor</a><button type="button" class="button compact" disabled={!!busy} onclick={() => loadTrim()}>New clip</button></div>{/if}
      </div>
      {#if clips.length}
        <label class="field">
          <span>Saved clips</span>
          <select value={selected?.id ?? ''} disabled={!!busy} onchange={(event) => loadTrim(project?.clips.find(clip => clip.id === event.currentTarget.value))}>
            <option value="">New clip</option>
            {#each clips as clip (clip.id)}<option value={clip.id}>{clip.name}</option>{/each}
          </select>
        </label>
      {/if}
      <form class="stack" onsubmit={save}>
        <label class="field"><span>Clip name</span><input bind:value={name} required maxlength="120" disabled={!!busy} /></label>
        <div class="time-fields">
          <label class="field"><span>Start (s)</span><input type="number" min="0" max={duration / 1000} step="0.001" bind:value={start} required disabled={!!busy} /></label>
          <label class="field"><span>End (s)</span><input type="number" min="0.1" max={duration / 1000} step="0.001" bind:value={end} required disabled={!!busy} /></label>
        </div>
        <div class="time-fields">
          <button type="button" class="button compact" disabled={!!busy} onclick={() => { start = position / 1000; }}>Set start to playhead</button>
          <button type="button" class="button compact" disabled={!!busy} onclick={() => { end = position / 1000; }}>Set end to playhead</button>
        </div>
        {#if !valid}<p class="field-help">Choose start and end times within the source, at least 0.1 s apart.</p>{/if}
        <div class="section-header">
          <button type="button" class="button compact" disabled={!valid} onclick={playSelection}>Play selection</button>
          {#if valid && startMs !== undefined && endMs !== undefined}
            <span class="mono muted">{timecode(endMs - startMs)}</span>
          {/if}
        </div>
        <div class="actions trim-actions">
          <button class="button" disabled={!valid || !dirty || !!busy}>{busy === 'save' ? 'Saving…' : 'Save clip'}</button>
          <button type="button" class="button primary" disabled={!selected || dirty || !!busy} onclick={exportClip}>{busy === 'export' ? 'Queuing…' : 'Export MP4'}</button>
        </div>
      </form>
    </section>
  {/snippet}

  {#snippet exportList(items: ProjectDetail['exports'])}
    {#if items.length}
      <section class="panel exports-panel">
        <h2>Exports</h2>
        <ul class="export-list">
          {#each items as item (item.id)}
            <li>
              <div><strong>{item.name}</strong><small class="muted">Revision {item.revision}</small>{#if item.job.error}<small class="export-error">{item.job.error}</small>{/if}</div>
              <div class="job-state" aria-live="polite">{jobLabel(item.job)}<JobProgress job={item.job} label={`Export progress for ${item.name}`} /></div>
              {#if item.asset_id}<a class="button compact" href={api.asset(item.asset_id, true)} download>Download MP4</a>{/if}
            </li>
          {/each}
        </ul>
      </section>
    {/if}
  {/snippet}

  {#if source && watchUrl}
    {@render exportList(project.exports)}
    {#if source.proxy_id}
      <details class="project-tools" bind:this={manualPane}>
        <summary>Source preview and manual trim</summary>
        <div class="editor-grid tools-content">
          {@render manualTools(source.proxy_id, source.name, project.clips)}
          {#if project.clips.length}<BatchPanel clips={project.clips} onChanged={refresh} />{/if}
        </div>
      </details>
    {/if}
    <details class="project-tools">
      <summary>Transcript tools</summary>
      <div class="stack tools-content">{@render transcriptTools(source.id, !!source.proxy_id)}</div>
    </details>
  {:else if source?.proxy_id}
    <div class="editor-grid">
      {@render manualTools(source.proxy_id, source.name, project.clips)}
      {@render transcriptTools(source.id, true)}
      {#if project.clips.length}<BatchPanel clips={project.clips} onChanged={refresh} />{/if}
      {@render exportList(project.exports)}
    </div>
  {/if}

  {#if !watchUrl && !source?.proxy_id}
    {@render uploadControls()}
  {/if}
{/if}

<style>
  .project-tools { margin-top: .6rem; }
  .project-tools summary { cursor: pointer; padding: .42rem 0; font-size: .86rem; font-weight: 620; }
  .tools-content { margin-top: .45rem; }
  .inline-upload { max-width: 38rem; gap: .6rem; padding-bottom: .45rem; }
  .inline-upload .actions { justify-content: start; }
  .confirm { display: flex; align-items: baseline; gap: .55rem; font-size: .9rem; }
</style>

<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import type { components } from './api/schema';
  import { api, errorMessage, request, send, type Job, type Transcript } from './api/client';
  import { timecode, youtubeTimestamp } from './format';

  type Schema = components['schemas'];
  type Range = Schema['TrimInput'];
  type Heatmap = Schema['HeatmapView'];
  type ReviewMoment = Range & { score?: number };
  type Generation = Omit<Schema['GenerateInput'], 'request_id'>;
  type Layout = NonNullable<Generation['layout']>;
  type Aspect = NonNullable<Generation['aspect']>;
  type Effect = NonNullable<Generation['captions']>['effect'];
  type Title = NonNullable<Generation['title_overlay']>;
  type Position = Title['position'];
  const subtitleY: Record<Position, number> = { top: .16, center: .5, bottom: .78 };
  const titleTop: Record<Position, number> = { top: 8, center: 44.5, bottom: 81 };
  type Draft = {
    moments: ReviewMoment[]; video?: Heatmap['video']; picked: string[]; seconds: number; layout: Layout; captionMode: string;
    fontId: string; color: string; size: number; effect?: Effect; pending?: { payload: string; id: string };
    title?: Title; subtitlePosition?: Position; subtitleOpacity?: number;
    aspect?: Aspect; padding?: number; limit?: number; stroke?: string; strokeWidth?: number;
  };

  let {
    sourceId, watchUrl, mediaReady, mediaDuration, hasAudio, transcript,
    localMode = false, workspace = false, sourcePending = false, prepareReference, onChooseLocal, onGenerated
  }: {
    sourceId?: string;
    watchUrl?: string;
    mediaReady: boolean;
    mediaDuration: number;
    hasAudio: boolean;
    transcript?: Transcript;
    localMode?: boolean;
    workspace?: boolean;
    sourcePending?: boolean;
    prepareReference?: () => Promise<string>;
    onChooseLocal?: () => void;
    onGenerated: () => Promise<void>;
  } = $props();

  let moments = $state<ReviewMoment[]>([]);
  let video = $state<Heatmap['video']>();
  let picked = $state<string[]>([]);
  let seconds = $state(45);
  let layout = $state<Layout>('center');
  let aspect = $state<Aspect>('9:16');
  let padding = $state(0);
  let limit = $state(10);
  let searchMode = $state<'heatmap' | 'manual'>('heatmap');
  let captionMode = $state('off');
  let fontId = $state('');
  let color = $state('#FFFFFF');
  let stroke = $state('#101116');
  let strokeWidth = $state<number>();
  let size = $state(56);
  let captionEffect = $state<Effect>('static');
  let subtitlePosition = $state<Position>('bottom');
  let subtitleOpacity = $state(0);
  let title = $state<Title>({ text: '', position: 'top', background_opacity: 0 });
  let first = $state<number>();
  let last = $state<number>();
  let heatmapStatus = $state<Heatmap['status']>();
  let transcripts = $state<Transcript[]>([]);
  let fonts = $state<Schema['LibraryView'][]>([]);
  let asrAvailable = $state(false);
  let asrModel = $state('');
  let busy = $state('');
  let error = $state('');
  let message = $state('');
  let pending = $state<Draft['pending']>();
  let restored = $state(false);
  let active = true;
  const key = (item: Range) => `${item.start_ms}-${item.end_ms}`;
  const settingsVisible = $derived(mediaReady || localMode);
  const thumbnail = $derived(watchUrl ? `https://i.ytimg.com/vi/${encodeURIComponent(new URL(watchUrl).searchParams.get('v') ?? '')}/mqdefault.jpg` : undefined);
  const selected = $derived(moments.filter((item) => picked.includes(key(item))));
  const outside = $derived(mediaReady && selected.some((item) => item.end_ms > mediaDuration));
  const versions = $derived(transcript && !transcripts.some((item) => item.id === transcript.id)
    ? [transcript, ...transcripts] : transcripts);

  onMount(() => {
    try {
      const saved = sourceId && sessionStorage.getItem(`clippo-generator-${sourceId}`);
      if (saved) {
        const draft = JSON.parse(saved) as Draft;
        ({ moments, picked, seconds, layout, captionMode, fontId, color, size, pending } = draft);
        video = draft.video;
        captionEffect = draft.effect ?? 'static';
        title = draft.title ?? title;
        subtitlePosition = draft.subtitlePosition ?? 'bottom';
        subtitleOpacity = draft.subtitleOpacity ?? 0;
        aspect = draft.aspect ?? '9:16';
        padding = draft.padding ?? 0;
        limit = draft.limit ?? 10;
        stroke = draft.stroke ?? '#101116';
        strokeWidth = draft.strokeWidth;
      }
    } catch {
      // Session storage may be unavailable in private contexts.
    }
    restored = true;
  });
  onDestroy(() => { active = false; });

  async function loadRenderSettings() {
    try {
      const [versions, library, speech] = await Promise.all([
        sourceId && mediaReady ? api.transcripts(sourceId).then((result) => result.items) : Promise.resolve([]),
        request<Schema['LibraryView'][]>('/library/fonts'),
        request<{ available: boolean; model?: string | null }>('/providers/asr')
      ]);
      if (!active) return;
      transcripts = versions;
      fonts = library;
      asrAvailable = speech.available;
      asrModel = speech.model ?? '';
    } catch (cause) {
      if (active) error = errorMessage(cause);
    }
  }

  $effect(() => {
    if (restored && settingsVisible) void loadRenderSettings();
  });

  $effect(() => {
    if (!restored || !sourceId) return;
    const draft: Draft = {
      moments, video, picked, seconds, layout, captionMode, fontId, color, size, effect: captionEffect, pending,
      title, subtitlePosition, subtitleOpacity, aspect, padding, limit, stroke, strokeWidth
    };
    try { sessionStorage.setItem(`clippo-generator-${sourceId}`, JSON.stringify(draft)); } catch { /* Optional draft. */ }
  });

  let previewFont = $state('');
  $effect(() => {
    const id = fonts.find((item) => item.id === fontId)?.id;
    previewFont = '';
    if (!id) return;
    const face = new FontFace('ClippoGeneratorFont', `url(/api/v1/library/${encodeURIComponent(id)}/content)`);
    let disposed = false;
    void face.load().then(() => {
      if (!disposed) { document.fonts.add(face); previewFont = face.family; }
    }).catch(() => {});
    return () => { disposed = true; document.fonts.delete(face); };
  });

  async function perform(action: string, work: () => Promise<void>) {
    if (busy) return;
    busy = action;
    error = message = '';
    try { await work(); }
    catch (cause) { if (active) error = errorMessage(cause); }
    finally { if (active) busy = ''; }
  }

  function addMoment(item: Range) {
    const id = key(item);
    if (!moments.some((existing) => key(existing) === id)) moments = [...moments, item];
    if (!picked.includes(id) && picked.length < 10) picked = [...picked, id];
  }

  export function addSuggestion(start: number, end: number) {
    addMoment({ name: 'Transcript moment', start_ms: start, end_ms: end });
    document.getElementById('youtube-generator')?.scrollIntoView({ block: 'start' });
  }

  function find(event: SubmitEvent) {
    event.preventDefault();
    void perform('find', async () => {
      const id = sourceId ?? await prepareReference?.();
      if (!id) return;
      const query = new URLSearchParams({ seconds: String(seconds) });
      if (padding) query.set('padding', String(padding));
      if (limit !== 10) query.set('limit', String(limit));
      const found = await request<Heatmap>(`/sources/${id}/youtube/moments?${query}`);
      heatmapStatus = found.status;
      video = found.video ?? video;
      if (found.status !== 'available') return;
      const retained = moments.filter((item) => item.name !== 'Most replayed');
      const matches = found.moments.map((item) => ({ ...item, name: 'Most replayed' }));
      moments = [...new Map([...retained, ...matches].map((item) => [key(item), item])).values()];
      const retainedSelection = retained.filter((item) => picked.includes(key(item))).map(key);
      picked = [...new Set([...retainedSelection, ...matches.map(key)])].slice(0, 10);
    });
  }

  function addManual(event: SubmitEvent) {
    event.preventDefault();
    if (first === undefined || last === undefined || last - first < .1) {
      error = 'Enter an end timestamp at least 0.1 seconds after the start.';
      return;
    }
    const start = Math.round(first * 1000);
    const end = Math.round(last * 1000);
    void perform('range', async () => {
      if (!localMode && !sourceId && !(await prepareReference?.())) return;
      const duration = mediaDuration || 14_400_000;
      if (end > duration) throw new Error('Choose a timestamp within the source duration.');
      const localPadding = localMode ? padding * 1000 : 0;
      addMoment({
        name: 'Manual moment', start_ms: Math.max(0, start - localPadding),
        end_ms: Math.min(duration, end + localPadding)
      });
      first = last = undefined;
    });
  }

  function toggle(item: Range, checked: boolean) {
    const id = key(item);
    picked = checked ? [...picked, id] : picked.filter((value) => value !== id);
  }

  function uploadFont(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    input.value = '';
    void perform('font', async () => {
      const font = await api.uploadFont(file);
      if (!fonts.some((item) => item.id === font.id)) fonts = [...fonts, font];
      fontId = font.id;
    });
  }

  async function captionTranscript(id: string, mode: string) {
    if (mode !== 'auto') return mode;
    let job = await send<Job>('POST', `/sources/${id}/transcribe`, {});
    while (active && ['queued', 'running', 'cancel_requested'].includes(job.state)) {
      message = 'Preparing automatic subtitles from the attached MP4…';
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (!active) return '';
      job = await request<Job>(`/jobs/${job.id}`);
    }
    if (job.state !== 'succeeded') throw new Error(job.error ?? 'Automatic subtitles did not finish.');
    transcripts = (await api.transcripts(id)).items;
    const automatic = transcripts.find((item) => item.name === 'Offline transcription');
    if (!automatic) throw new Error('The local speech model did not return a subtitle transcript.');
    return automatic.id;
  }

  async function copyTimestamp(item: Range) {
    if (!watchUrl) return;
    try {
      await navigator.clipboard.writeText(youtubeTimestamp(watchUrl, item.start_ms));
      error = '';
      message = 'YouTube timestamp link copied.';
    } catch {
      message = '';
      error = 'Could not copy the timestamp. Open the moment on YouTube to copy its link.';
    }
  }

  function generate() {
    if (busy || !sourceId || !mediaReady || !selected.length || outside) return;
    const id = sourceId;
    void perform('generate', async () => {
      const clips = selected.map(({ name, start_ms, end_ms }, index) => ({
        name: `${name} ${index + 1}`, start_ms, end_ms
      }));
      const transcriptId = captionMode === 'off' ? '' : await captionTranscript(id, captionMode);
      if (!active) return;
      const values: Generation = {
        clips, layout, aspect,
        title_overlay: title.text.trim() ? { ...title, text: title.text.trim() } : null,
        captions: transcriptId ? {
          transcript_id: transcriptId, font_id: fontId || null, fill: color, size,
          effect: captionEffect, active: '#F9DE68', stroke, stroke_width: strokeWidth ?? null, y: subtitleY[subtitlePosition],
          max_words: 5, offset_ms: 0, background_opacity: subtitleOpacity
        } : null
      };
      const payload = JSON.stringify(values);
      if (pending?.payload !== payload) pending = { payload, id: crypto.randomUUID() };
      const route = localMode ? `/sources/${id}/generate` : `/sources/${id}/youtube/generate`;
      const exports = await send<Schema['ExportView'][]>('POST', route, {
        ...values, request_id: pending.id
      });
      pending = undefined;
      message = `${exports.length} ${exports.length === 1 ? 'clip' : 'clips'} queued. Track progress in Exports.`;
      await onGenerated();
    });
  }
</script>

{#snippet ratioField()}
  <label class="field"><span id="generator-aspect-label">Ratio</span>
    <select aria-labelledby="generator-aspect-label" bind:value={aspect} disabled={!!busy}>
      <option value="9:16">9:16 (Shorts)</option><option value="16:9">16:9</option>
      <option value="1:1">1:1</option><option value="4:5">4:5</option>
    </select>
  </label>
{/snippet}

{#snippet manualFields()}
  <form class="actions moment-actions" onsubmit={addManual}>
    <label class="field"><span>Start time (s)</span><input type="number" min="0" max="14400" step=".001" required bind:value={first} disabled={!!busy || sourcePending} /></label>
    <label class="field"><span>End time (s)</span><input type="number" min=".1" max={mediaDuration ? mediaDuration / 1000 : 14400} step=".001" required bind:value={last} disabled={!!busy || sourcePending} /></label>
    {#if localMode}
      <label class="field"><span>Padding (s)</span><input type="number" min="0" max="30" required bind:value={padding} disabled={!!busy} /></label>
    {/if}
    <button class="button" disabled={!!busy || sourcePending}>Add moment</button>
  </form>
{/snippet}

{#snippet momentList()}
  <ul class="moment-list" aria-label="Available moments">
    {#each moments as item (key(item))}
      <li class="moment">
        {#if !settingsVisible && thumbnail}
          <div class="segment-thumbnail">
            <img src={thumbnail} alt="" loading="lazy" referrerpolicy="no-referrer" />
            <span class="mono">{timecode(item.start_ms)}</span>
          </div>
        {/if}
        {#snippet momentTime()}
          <span>
            <strong class="mono">{timecode(item.start_ms)} → {timecode(item.end_ms)}</strong>
            <small class="muted">{Math.round((item.end_ms - item.start_ms) / 1000)}s · {item.name}</small>
          </span>
        {/snippet}
        {#if settingsVisible}
          <label class="moment-label">
            <input type="checkbox" checked={picked.includes(key(item))} disabled={!!busy || (!picked.includes(key(item)) && picked.length >= 10)}
              onchange={(event) => toggle(item, event.currentTarget.checked)} />
            {@render momentTime()}
          </label>
        {:else}
          <div class="moment-label">{@render momentTime()}</div>
        {/if}
        {#if watchUrl}
          <div class="actions moment-links">
            {#if !settingsVisible && item.score !== undefined}
              <span class="score" aria-label="Most Replayed score {item.score.toFixed(2)}">{item.score.toFixed(2)}</span>
            {/if}
            <a class="button compact" href={youtubeTimestamp(watchUrl, item.start_ms)} target="_blank" rel="noopener noreferrer"
              aria-label="Open moment on YouTube">Preview ↗</a>
            <button class="button compact" aria-label="Copy timestamp" title="Copy timestamp link"
              onclick={() => copyTimestamp(item)}>Copy</button>
          </div>
        {/if}
      </li>
    {/each}
  </ul>
{/snippet}

<section id="youtube-generator" class={['generator', { 'single-column': !settingsVisible || workspace, 'reference-review': !settingsVisible }]}
  aria-label={localMode ? 'Local clip generator' : mediaReady ? 'YouTube clip generator' : 'YouTube timestamp review'}>
  <section class="pane moment-pane stack">
    {#if !settingsVisible && watchUrl}
      <div class="reference-source">
        {#if thumbnail}<img src={thumbnail} alt="" loading="lazy" referrerpolicy="no-referrer" />{/if}
        <div>
          <h2>{video?.title ?? 'YouTube video'}</h2>
          {#if video?.channel || video?.duration_ms}
            <p class="field-help">
              {video?.channel ?? ''}{video?.channel && video?.duration_ms ? ' · ' : ''}
              {video?.duration_ms ? timecode(video.duration_ms) : ''}
            </p>
          {/if}
          <a class="source-link" href={watchUrl} target="_blank" rel="noopener noreferrer">Watch source on YouTube ↗</a>
        </div>
      </div>
    {:else if settingsVisible}
      <div class="section-header">
        <h2>{localMode ? 'Clip ranges' : 'Find moments'}</h2>
        {#if watchUrl}
          <a class="button compact" href={watchUrl} target="_blank" rel="noopener noreferrer">Watch source on YouTube</a>
        {/if}
      </div>
    {/if}
    {#snippet scanModeField()}
      <label class="field scan-mode"><span id="scan-mode-label">Mode</span>
        <select aria-labelledby="scan-mode-label" bind:value={searchMode} disabled={!!busy}>
          <option value="heatmap">Scan heatmap (Most Replayed)</option><option value="manual">Custom start/end</option>
        </select>
      </label>
    {/snippet}
    {#if localMode || searchMode === 'manual'}
      {#if !localMode}
        <div class={['actions moment-actions', { 'scan-fields manual-mode': !settingsVisible }]}>
          {@render scanModeField()}
          {#if !settingsVisible}{@render ratioField()}{/if}
        </div>
      {/if}
      {@render manualFields()}
    {:else}
      <form id="clipper-scan" class={['actions moment-actions', { 'scan-fields': !settingsVisible }]} onsubmit={find}>
        {@render scanModeField()}
        {#if !settingsVisible}{@render ratioField()}{/if}
        <label class="field"><span>Clip length (s)</span><input type="number" min="15" max="180" required bind:value={seconds} disabled={!!busy} /></label>
        <label class="field"><span>Padding (s)</span><input type="number" min="0" max="30" required bind:value={padding} disabled={!!busy} /></label>
        <label class="field"><span>Max moments</span><input type="number" min="1" max="10" required bind:value={limit} disabled={!!busy} /></label>
        <div class="scan-actions">
          <button class="button primary" disabled={!!busy}>{busy === 'find' ? 'Scanning…' : 'Scan heatmap'}</button>
          {#if !settingsVisible}
            <div class="ratio-guide" role="img" aria-label={`${aspect} aspect ratio guide`}>
              <span style:aspect-ratio={aspect.replace(':', ' / ')}></span>
              <p class="field-help">{aspect} framing guide</p>
            </div>
          {/if}
        </div>
      </form>
    {/if}
    {#if !settingsVisible && searchMode === 'manual'}
      <div class="ratio-guide" role="img" aria-label={`${aspect} aspect ratio guide`}>
        <span style:aspect-ratio={aspect.replace(':', ' / ')}></span>
        <p class="field-help">{aspect} framing guide</p>
      </div>
    {/if}
    {#if heatmapStatus === 'no_markers'}
      <p class="muted">No Most Replayed moments were available. Add a timestamp or use Transcript tools below.</p>
    {:else if heatmapStatus === 'unavailable'}
      <p class="muted">YouTube timing data could not be reached. Try again, add a timestamp, or use Transcript tools below.</p>
    {/if}
    {#if settingsVisible && moments.length}{@render momentList()}{/if}
    {#if !settingsVisible}
      <div class="subtitle-entry">
        <span class="field-help">Style captions and transcribe audio from a local MP4.</span>
        {#if onChooseLocal}
          <button type="button" class="button compact" disabled={!!busy} onclick={onChooseLocal}>Font &amp; auto subtitles</button>
        {:else}
          <a class="button compact" href="/?source=local">Font &amp; auto subtitles</a>
        {/if}
      </div>
    {/if}
    {#if !localMode && searchMode === 'heatmap'}
      <details class="disclosure">
        <summary>Add timestamp</summary>
        {@render manualFields()}
      </details>
    {/if}
  </section>

  {#if !settingsVisible}
    <section class="panel segment-panel" aria-label="Segments">
      <div class="section-header">
        <h2>Segments</h2>
        <span class="field-help">{moments.length} {moments.length === 1 ? 'segment' : 'segments'}</span>
      </div>
      {#if moments.length}
        {@render momentList()}
      {:else}
        <p class="field-help">Scan for Most Replayed moments or enter a time range.</p>
      {/if}
    </section>
  {/if}

  {#if settingsVisible}
    <section class="pane settings-pane stack">
      <h2>Clip settings</h2>
      <div class="settings-main">
        <div class={['preview', { split: layout !== 'center' }]} style:aspect-ratio={aspect.replace(':', ' / ')} aria-label="Layout preview">
          <span>{aspect}</span>
          {#if layout !== 'center'}<span class="facecam">Facecam · {layout === 'split-left' ? 'left' : 'right'}</span>{/if}
          {#if title.text.trim()}
            <span class="title-preview" style:top={`${titleTop[title.position]}%`}
              style:background-color={`rgb(0 0 0 / ${title.background_opacity}%)`}>{title.text}</span>
          {/if}
          {#if captionMode !== 'off'}
            <span class="sample" style:color={color} style:font-family={previewFont || 'sans-serif'} style:font-size={`${size / 7}px`}
              style:top={`${subtitleY[subtitlePosition] * 100}%`}
              style:background-color={`rgb(0 0 0 / ${subtitleOpacity}%)`}>Caption preview</span>
          {/if}
        </div>
        <div class="stack">
          {@render ratioField()}
          <label class="field"><span id="generator-layout-label">Layout</span>
            <select aria-labelledby="generator-layout-label" bind:value={layout} disabled={!!busy}>
              <option value="center">Center crop</option>
              <option value="split-left">Split · left facecam</option>
              <option value="split-right">Split · right facecam</option>
            </select>
          </label>
          <label class="field"><span id="generator-captionMode-label">Subtitles</span>
            <select aria-labelledby="generator-captionMode-label" bind:value={captionMode} disabled={!!busy}>
              <option value="off">Off</option>
              <option value="auto" disabled={!asrAvailable}>Automatic · local Whisper</option>
              {#each versions as version (version.id)}<option value={version.id}>{version.name}</option>{/each}
            </select>
          </label>
        </div>
      </div>
      <details class="disclosure">
        <summary>Title overlay</summary>
        <div class="subtitle-fields">
          <label class="field full-width"><span>Title text</span>
            <input type="text" maxlength="120" placeholder="e.g. The moment everything changed" bind:value={title.text} disabled={!!busy} />
          </label>
          <label class="field"><span id="generator-title-position-label">Title position</span>
            <select aria-labelledby="generator-title-position-label" bind:value={title.position} disabled={!!busy}>
              <option value="top">Top</option><option value="center">Center</option><option value="bottom">Bottom</option>
            </select>
          </label>
          <label class="field"><span>Title background opacity ({title.background_opacity}%)</span>
            <input type="range" min="0" max="100" bind:value={title.background_opacity} disabled={!!busy} />
          </label>
          <div class="actions">
            <button class="button compact" type="button" disabled={!!busy}
              onclick={() => { title.position = 'center'; title.background_opacity = 60; }}>Use center strip</button>
          </div>
        </div>
      </details>
      <details class="disclosure" open={workspace}>
        <summary>Subtitle styling</summary>
        <div class="subtitle-fields">
          {#if !asrAvailable}<p class="field-help">Configure local Whisper for automatic subtitles, or import a transcript.</p>{/if}
          <label class="field"><span>Whisper model</span>
            <input value={asrModel || 'No model installed'} readonly />
          </label>
          <label class="field"><span id="generator-fontId-label">Font</span>
            <select aria-labelledby="generator-fontId-label" bind:value={fontId} disabled={!!busy}>
              <option value="">Default</option>
              {#each fonts as font (font.id)}<option value={font.id}>{font.name}</option>{/each}
            </select>
          </label>
          <label class="field font-upload"><span>Upload font</span><input type="file" accept=".ttf,.otf" onchange={uploadFont} disabled={!!busy} /></label>
          <label class="field"><span id="generator-captionEffect-label">Caption style</span>
            <select aria-labelledby="generator-captionEffect-label" bind:value={captionEffect} disabled={!!busy}>
              <option value="static">Static</option>
              <option value="word-highlight">Word highlight</option>
              <option value="word-pop">Word pop</option>
              <option value="word-reveal">Word reveal</option>
              <option value="highlight-box">Highlight box</option>
            </select>
          </label>
          <label class="field"><span id="generator-subtitle-position-label">Subtitle position</span>
            <select aria-labelledby="generator-subtitle-position-label" bind:value={subtitlePosition} disabled={!!busy}>
              <option value="top">Top</option><option value="center">Center</option><option value="bottom">Bottom</option>
            </select>
          </label>
          <label class="field"><span>Subtitle background opacity ({subtitleOpacity}%)</span>
            <input type="range" min="0" max="100" bind:value={subtitleOpacity} disabled={!!busy} />
          </label>
          <label class="field"><span>Stroke color</span><input type="color" bind:value={stroke} disabled={!!busy} /></label>
          <label class="field"><span>Stroke width (px)</span>
            <input type="number" min="0" max="12" bind:value={strokeWidth} placeholder="Auto" disabled={!!busy} />
          </label>
          <div class="actions">
            <label class="field"><span>Text color</span><input type="color" bind:value={color} disabled={!!busy} /></label>
            <label class="field"><span>Font size</span><input type="range" min="16" max="144" bind:value={size} disabled={!!busy} /></label>
          </div>
        </div>
      </details>
    </section>
  {/if}

  {#if message}<p class="notice feedback" role="status">{message}</p>{/if}
  {#if error}<p class="notice error feedback" role="alert">{error}</p>{/if}

  {#if settingsVisible}
    <div class="generator-footer" aria-label="Generation controls">
      <div>
        <strong>{picked.length ? `${picked.length} selected` : 'Select a moment'}</strong>
        {#if localMode && !mediaReady}
          <p class="field-help">Import a video to render clips.</p>
        {:else if outside}
          <p class="field-help">Deselect moments beyond the video’s duration.</p>
        {:else if captionMode === 'auto' && !hasAudio}
          <p class="field-help">Automatic subtitles need audio.</p>
        {/if}
      </div>
      <button class="button primary" onclick={generate}
        disabled={!!busy || !mediaReady || !selected.length || outside || (captionMode === 'auto' && (!asrAvailable || !hasAudio))}>
        {busy === 'generate' ? 'Preparing clips…' : 'Generate clips'}
      </button>
    </div>
  {/if}
</section>

<style>
  .generator {
    display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); margin-bottom: .85rem;
    border: 1px solid var(--border); border-radius: .85rem; background: var(--panel);
  }
  .generator.single-column { grid-template-columns: minmax(0, 1fr); }
  .generator.reference-review { border: 0; background: transparent; gap: .75rem; }
  .reference-review .moment-pane, .segment-panel { border: 1px solid #40354e; border-radius: .85rem; background: #171424; }
  .reference-source {
    display: grid; grid-template-columns: minmax(5rem, 8rem) minmax(0, 1fr); gap: .75rem; align-items: center;
    padding: .6rem; border: 1px solid #40354e; border-radius: .68rem; background: #110f1e;
  }
  .reference-source img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: .48rem; }
  .reference-source h2 { overflow-wrap: anywhere; }
  .source-link { color: var(--accent); font-size: .8rem; display: inline-block; margin-top: .25rem; }
  .source-link:hover { text-decoration: underline; }
  .reference-review .scan-fields { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: .65rem; }
  .scan-fields .field { grid-column: span 2; }
  .scan-fields .field:nth-child(-n + 2) { grid-column: span 3; }
  .moment-actions.scan-fields input, .moment-actions.scan-fields select { width: 100%; }
  .scan-actions { display: flex; align-items: center; flex-wrap: wrap; gap: .7rem; }
  .scan-fields .scan-actions { grid-column: 1 / -1; }
  .segment-panel .section-header { margin-bottom: .6rem; }
  .segment-panel .moment-list { display: grid; gap: .45rem; max-height: min(43vh, 27rem); }
  .segment-panel .moment {
    display: grid; grid-template-columns: clamp(4.25rem, 16%, 7rem) minmax(0, 1fr) auto; gap: .65rem;
    padding: .45rem; border: 1px solid #40354e; border-radius: .65rem; background: #110f1e;
  }
  .segment-panel .moment:has(:focus-visible), .segment-panel .moment:hover { border-color: #8c6abb; }
  .segment-thumbnail { position: relative; overflow: hidden; border-radius: .45rem; background: var(--field); }
  .segment-thumbnail img { width: 100%; aspect-ratio: 16 / 9; object-fit: cover; display: block; }
  .segment-thumbnail span {
    position: absolute; inset: auto auto .2rem .2rem; padding: .08rem .25rem;
    background: #000c; border-radius: .25rem; font-size: .65rem;
  }
  .score { color: var(--accent); padding: .12rem .38rem; border: 1px solid #66507e; border-radius: 1rem; font-size: .74rem; }
  .single-column .settings-pane { border-left: 0; border-top: 1px solid var(--border); }
  .ratio-guide { display: flex; align-items: center; gap: .5rem; color: var(--muted); }
  .ratio-guide span { height: 1.6rem; border: 1px solid var(--accent); border-radius: .2rem; }
  .moment-actions select { width: 8.5rem; }
  .scan-mode { flex: 1 1 15rem; }
  .moment-actions .scan-mode select { width: 100%; }
  .pane { min-width: 0; padding: 1rem; gap: .7rem; }
  .settings-pane { border-left: 1px solid var(--border); }
  .subtitle-entry { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: .45rem .8rem; padding-top: .55rem; border-top: 1px solid var(--border); }
  .moment-pane p { font-size: .88rem; }
  .moment-list { list-style: none; margin: 0; padding: 0; max-height: 13rem; overflow: auto; scrollbar-width: thin; scrollbar-color: #55586a transparent; scrollbar-gutter: stable; }
  .moment { display: flex; justify-content: space-between; align-items: center; gap: .5rem; padding: .42rem .4rem .42rem 0; border-top: 1px solid var(--border); }
  .moment-label { display: flex; align-items: center; gap: .45rem; min-width: 0; font-size: .84rem; }
  .moment small { display: block; }
  .moment-label strong { overflow-wrap: anywhere; }
  .moment-links { flex-shrink: 0; }
  .moment-actions { justify-content: start; align-items: end; }
  .moment-actions input { width: 7rem; }
  .settings-main { display: grid; grid-template-columns: 4.75rem minmax(0, 1fr); align-items: center; gap: .8rem; }
  .settings-main .stack { min-width: 0; gap: .55rem; }
  .preview {
    width: 100%; aspect-ratio: 9 / 16; position: relative; display: grid; place-items: center; overflow: hidden;
    border-radius: .55rem; border: 1px solid var(--border); background: #101116; font-size: .7rem;
  }
  .preview.split { align-content: start; padding-top: .35rem; }
  .facecam { position: absolute; bottom: 0; height: 25%; width: 100%; display: grid; place-items: center; background: #303246; font-size: .55rem; text-align: center; }
  .title-preview, .sample {
    position: absolute; inset-inline: 0; font-weight: 700; text-align: center; line-height: 1.05;
  }
  .title-preview {
    display: grid; align-items: center; height: 11%; padding-inline: .15rem; overflow: hidden; font-size: .55rem;
    overflow-wrap: anywhere;
  }
  .sample { transform: translateY(-50%); padding: .12rem .15rem; text-shadow: 0 1px 3px #000; }
  .disclosure { min-width: 0; font-size: .85rem; }
  .disclosure summary { cursor: pointer; padding-block: .3rem; font-weight: 620; }
  .disclosure form, .subtitle-fields { margin-top: .55rem; }
  .subtitle-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem; }
  .subtitle-fields > p, .subtitle-fields > .actions, .subtitle-fields > .font-upload, .subtitle-fields > .full-width { grid-column: 1 / -1; }
  .subtitle-fields > .actions { justify-content: start; }
  .feedback, .generator-footer { grid-column: 1 / -1; }
  .feedback { margin: .4rem 1rem; }
  .generator-footer {
    position: sticky; bottom: 0; z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: .75rem;
    padding: .65rem 1rem; border-top: 1px solid var(--border); border-radius: 0 0 .85rem .85rem; background: var(--panel);
  }
  .generator-footer strong { font-size: .87rem; }
  .generator-footer > button { flex-shrink: 0; }
  @media (max-width: 680px) {
    .generator { grid-template-columns: minmax(0, 1fr); }
    .settings-pane { border-left: 0; border-top: 1px solid var(--border); }
    .pane { padding: .75rem; }
    .generator-footer { padding-inline: .75rem; }
    .reference-review .scan-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .scan-fields .field, .scan-fields .field:nth-child(-n + 2) { grid-column: auto; }
    .scan-fields .field.scan-mode { grid-column: 1 / -1; }
    .segment-panel .moment { grid-template-columns: 4.5rem minmax(0, 1fr); }
    .segment-panel .moment-links { grid-column: 2; justify-content: start; }
    .segment-thumbnail { grid-row: span 2; }
    .moment-list { max-height: 10rem; }
  }
</style>

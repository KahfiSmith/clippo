<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import type { components } from './api/schema';
  import { api, errorMessage, request, send, type Job, type Transcript } from './api/client';
  import { timecode, youtubeTimestamp } from './format';

  type Schema = components['schemas'];
  type Range = Schema['TrimInput'];
  type Heatmap = Schema['HeatmapView'];
  type Generation = Omit<Schema['GenerateInput'], 'request_id'>;
  type Layout = NonNullable<Generation['layout']>;
  type Effect = NonNullable<Generation['captions']>['effect'];
  type Draft = {
    moments: Range[]; picked: string[]; seconds: number; layout: Layout; captionMode: string;
    fontId: string; color: string; size: number; effect?: Effect; pending?: { payload: string; id: string };
  };

  let { sourceId, watchUrl, mediaReady, mediaDuration, hasAudio, transcript, onGenerated }: {
    sourceId: string;
    watchUrl: string;
    mediaReady: boolean;
    mediaDuration: number;
    hasAudio: boolean;
    transcript?: Transcript;
    onGenerated: () => Promise<void>;
  } = $props();

  let moments = $state<Range[]>([]);
  let picked = $state<string[]>([]);
  let seconds = $state(45);
  let layout = $state<Layout>('center');
  let captionMode = $state('off');
  let fontId = $state('');
  let color = $state('#FFFFFF');
  let size = $state(56);
  let captionEffect = $state<Effect>('static');
  let first = $state<number>();
  let last = $state<number>();
  let heatmapStatus = $state<Heatmap['status']>();
  let transcripts = $state<Transcript[]>([]);
  let fonts = $state<Schema['LibraryView'][]>([]);
  let asrAvailable = $state(false);
  let busy = $state('');
  let error = $state('');
  let message = $state('');
  let pending = $state<Draft['pending']>();
  let restored = $state(false);
  let active = true;
  const key = (item: Range) => `${item.start_ms}-${item.end_ms}`;
  const selected = $derived(moments.filter((item) => picked.includes(key(item))));
  const outside = $derived(mediaReady && selected.some((item) => item.end_ms > mediaDuration));
  const versions = $derived(transcript && !transcripts.some((item) => item.id === transcript.id)
    ? [transcript, ...transcripts] : transcripts);

  onMount(() => {
    try {
      const saved = sessionStorage.getItem(`clippo-generator-${sourceId}`);
      if (saved) {
        const draft = JSON.parse(saved) as Draft;
        ({ moments, picked, seconds, layout, captionMode, fontId, color, size, pending } = draft);
        captionEffect = draft.effect ?? 'static';
      }
    } catch {
      // Session storage may be unavailable in private contexts.
    }
    restored = true;
    void perform('settings', async () => {
      [transcripts, fonts, asrAvailable] = await Promise.all([
        api.transcripts(sourceId).then((result) => result.items),
        request<Schema['LibraryView'][]>('/library/fonts'),
        request<{ available: boolean }>('/providers/asr').then((result) => result.available)
      ]);
    });
  });
  onDestroy(() => { active = false; });

  $effect(() => {
    if (!restored) return;
    const draft: Draft = { moments, picked, seconds, layout, captionMode, fontId, color, size, effect: captionEffect, pending };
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
      const found = await request<Heatmap>(`/sources/${sourceId}/youtube/moments?seconds=${seconds}`);
      heatmapStatus = found.status;
      if (found.status !== 'available') return;
      const retained = moments.filter((item) => item.name !== 'Most replayed' || picked.includes(key(item)));
      const matches = found.moments.map(({ start_ms, end_ms }) => ({ name: 'Most replayed', start_ms, end_ms }));
      moments = [...new Map([...retained, ...matches].map((item) => [key(item), item])).values()];
      if (!picked.length) picked = matches.map(key);
    });
  }

  function addManual(event: SubmitEvent) {
    event.preventDefault();
    if (first === undefined || last === undefined || last - first < .1) {
      error = 'Enter an end timestamp at least 0.1 seconds after the start.';
      return;
    }
    error = '';
    addMoment({ name: 'Manual moment', start_ms: Math.round(first * 1000), end_ms: Math.round(last * 1000) });
    first = last = undefined;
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

  async function captionTranscript(mode: string) {
    if (mode !== 'auto') return mode;
    let job = await send<Job>('POST', `/sources/${sourceId}/transcribe`, {});
    while (active && ['queued', 'running', 'cancel_requested'].includes(job.state)) {
      message = 'Preparing automatic subtitles from the attached MP4…';
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (!active) return '';
      job = await request<Job>(`/jobs/${job.id}`);
    }
    if (job.state !== 'succeeded') throw new Error(job.error ?? 'Automatic subtitles did not finish.');
    transcripts = (await api.transcripts(sourceId)).items;
    const automatic = transcripts.find((item) => item.name === 'Offline transcription');
    if (!automatic) throw new Error('The local speech model did not return a subtitle transcript.');
    return automatic.id;
  }

  function generate() {
    if (!mediaReady || !selected.length || outside) return;
    void perform('generate', async () => {
      const clips = selected.map((item, index) => ({ ...item, name: `${item.name} ${index + 1}` }));
      const transcriptId = captionMode === 'off' ? '' : await captionTranscript(captionMode);
      if (!active) return;
      const values: Generation = {
        clips, layout,
        captions: transcriptId ? {
          transcript_id: transcriptId, font_id: fontId || null, fill: color, size,
          effect: captionEffect, active: '#F9DE68', stroke: '#101116', y: .78, max_words: 5, offset_ms: 0
        } : null
      };
      const payload = JSON.stringify(values);
      if (pending?.payload !== payload) pending = { payload, id: crypto.randomUUID() };
      const exports = await send<Schema['ExportView'][]>('POST', `/sources/${sourceId}/youtube/generate`, {
        ...values, request_id: pending.id
      });
      pending = undefined;
      message = `${exports.length} ${exports.length === 1 ? 'clip' : 'clips'} queued. Follow progress in Exports below.`;
      await onGenerated();
    });
  }
</script>

<section id="youtube-generator" class="generator" aria-label="YouTube clip generator">
  <section class="panel stack">
    <div class="section-header">
      <h2>Find moments</h2>
      <a class="button compact" href={watchUrl} target="_blank" rel="noopener noreferrer">Watch source on YouTube</a>
    </div>
    <form class="actions moment-actions" onsubmit={find}>
      <label class="field"><span>Suggested clip length (s)</span><input type="number" min="15" max="180" required bind:value={seconds} disabled={!!busy} /></label>
      <button class="button primary" disabled={!!busy}>{busy === 'find' ? 'Finding…' : 'Find moments'}</button>
    </form>
    {#if heatmapStatus === 'no_markers'}
      <p class="muted">No Most Replayed moments were available. Add a timestamp or use Transcript tools below.</p>
    {:else if heatmapStatus === 'unavailable'}
      <p class="muted">YouTube timing data could not be reached. Try again, add a timestamp, or use Transcript tools below.</p>
    {:else if !moments.length}
      <p class="muted">Find candidates from YouTube’s Most Replayed data or enter timestamps yourself.</p>
    {/if}
    {#each moments as item (key(item))}
      <div class="section-header moment">
        <label>
          <input type="checkbox" checked={picked.includes(key(item))} disabled={!!busy || (!picked.includes(key(item)) && picked.length >= 10)}
            onchange={(event) => toggle(item, event.currentTarget.checked)} />
          <strong class="mono">{timecode(item.start_ms)}–{timecode(item.end_ms)}</strong>
          <small class="muted">{item.name}</small>
        </label>
        <a class="button compact" href={youtubeTimestamp(watchUrl, item.start_ms)} target="_blank" rel="noopener noreferrer">Open moment on YouTube</a>
      </div>
    {/each}
    <details>
      <summary>Add timestamp</summary>
      <form class="actions moment-actions" onsubmit={addManual}>
        <label class="field"><span>Start time (s)</span><input type="number" min="0" max="14400" step=".001" required bind:value={first} disabled={!!busy} /></label>
        <label class="field"><span>End time (s)</span><input type="number" min=".1" max={mediaDuration ? mediaDuration / 1000 : 14400} step=".001" required bind:value={last} disabled={!!busy} /></label>
        <button class="button" disabled={!!busy}>Add moment</button>
      </form>
    </details>
  </section>

  <section class="panel stack">
    <h2>Clip settings</h2>
    <div class={['preview', { split: layout !== 'center' }]} aria-label="Vertical layout preview">
      <span>9:16</span>
      {#if layout !== 'center'}<span class="facecam">Facecam · {layout === 'split-left' ? 'left' : 'right'}</span>{/if}
      {#if captionMode !== 'off'}
        <span class="sample" style:color={color} style:font-family={previewFont || 'sans-serif'} style:font-size={`${size / 3.5}px`}>Caption preview</span>
      {/if}
    </div>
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
    {#if !asrAvailable}<p class="field-help">Configure local Whisper for automatic subtitles, or import a transcript.</p>{/if}
    <label class="field"><span id="generator-fontId-label">Font</span>
      <select aria-labelledby="generator-fontId-label" bind:value={fontId} disabled={!!busy}>
        <option value="">Default</option>
        {#each fonts as font (font.id)}<option value={font.id}>{font.name}</option>{/each}
      </select>
    </label>
    <label class="field"><span>Upload font</span><input type="file" accept=".ttf,.otf" onchange={uploadFont} disabled={!!busy} /></label>
    <label class="field"><span id="generator-captionEffect-label">Caption style</span>
      <select aria-labelledby="generator-captionEffect-label" bind:value={captionEffect} disabled={!!busy}>
        <option value="static">Static</option>
        <option value="word-highlight">Word highlight</option>
        <option value="word-pop">Word pop</option>
        <option value="word-reveal">Word reveal</option>
        <option value="highlight-box">Highlight box</option>
      </select>
    </label>
    <div class="actions">
      <label class="field"><span>Text color</span><input type="color" bind:value={color} disabled={!!busy} /></label>
      <label class="field"><span>Font size</span><input type="range" min="16" max="144" bind:value={size} disabled={!!busy} /></label>
    </div>
    {#if !mediaReady}
      <p class="field-help"><a href="#attach-video">Attach a matching MP4</a> to generate clips.</p>
    {:else if outside}
      <p class="notice error">Deselect any moments that extend beyond the attached video.</p>
    {:else if captionMode === 'auto' && !hasAudio}
      <p class="notice error">Automatic subtitles need a video with an audio track.</p>
    {/if}
    {#if picked.length}<p class="field-help">{picked.length} selected (up to 10)</p>{/if}
    <button class="button primary" onclick={generate}
      disabled={!!busy || !mediaReady || !selected.length || outside || (captionMode === 'auto' && (!asrAvailable || !hasAudio))}>
      {busy === 'generate' ? 'Preparing clips…' : 'Generate clips'}
    </button>
    {#if message}<p class="notice" role="status">{message}</p>{/if}
    {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  </section>
</section>

<style>
  .generator { display: grid; grid-template-columns: minmax(0, 1fr) minmax(16rem, 21rem); align-items: start; gap: 1rem; margin-bottom: 1rem; }
  .moment { padding-top: .65rem; border-top: 1px solid var(--border); flex-wrap: wrap; }
  .moment small { display: block; margin-left: 1.35rem; }
  .moment-actions { align-items: end; }
  .moment-actions input { max-width: 10rem; }
  details form { margin-top: .7rem; }
  .preview { margin: auto; width: min(11rem, 100%); aspect-ratio: 9 / 16; position: relative; display: grid; place-items: center; overflow: hidden; border-radius: .65rem; border: 1px solid var(--border); background: #101116; }
  .preview.split { align-content: start; padding-top: .7rem; }
  .facecam { position: absolute; bottom: 0; height: 25%; width: 100%; display: grid; place-items: center; background: #303246; }
  .sample { position: absolute; left: .2rem; right: .2rem; bottom: 18%; font-weight: 700; text-align: center; text-shadow: 0 1px 3px #000; }
  @media (max-width: 760px) { .generator { grid-template-columns: 1fr; } }
</style>

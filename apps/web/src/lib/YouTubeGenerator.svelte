<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import type { components } from './api/schema';
  import { api, ApiError, errorMessage, request, send, type Job, type Transcript } from './api/client';
  import { formatTimestampInput, parseTimestamp, timecode, youtubeTimestamp } from './format';
  import { animotion, singleWordPop } from './captionPresets';
  import SegmentPreview from './SegmentPreview.svelte';

  type Schema = components['schemas'];
  type Range = Schema['TrimInput'];
  type Heatmap = Schema['HeatmapView'];
  type ReviewMoment = Range & { score?: number };
  type Generation = Omit<Schema['GenerateInput'], 'request_id'>;
  type Layout = NonNullable<Generation['layout']>;
  type TrackingMode = Extract<Layout, 'auto' | 'person'>;
  type ManualLayout = Exclude<Layout, TrackingMode>;
  type Aspect = NonNullable<Generation['aspect']>;
  type Effect = NonNullable<Generation['captions']>['effect'];
  type Title = NonNullable<Generation['title_overlay']>;
  type Position = Title['position'];
  const subtitleY: Record<Position, number> = { top: .16, center: singleWordPop.y, bottom: .78 };
  const singleWordSample = ['Ini', 'baru', 'mulai.'];
  const titleTop: Record<Position, number> = { top: 8, center: 44.5, bottom: 81 };
  const fieldLabels: Record<string, string> = {
    clips: 'Selected moments', start_ms: 'Start time', end_ms: 'End time', name: 'Clip name',
    layout: 'Crop', speaker_fallback: 'Fallback crop', aspect: 'Ratio', seconds: 'Clip length',
    padding: 'Padding', limit: 'Max clips', captions: 'Subtitles',
    'captions.effect': 'Caption style', 'captions.font_id': 'Font Subtitle',
    'captions.whisper_model': 'Model (Whisper)', 'captions.transcript_id': 'Subtitle',
    'captions.size': 'Subtitle font size', 'captions.stroke_width': 'Stroke width',
    'captions.fill': 'Text color', 'captions.active': 'Active word color', 'captions.stroke': 'Stroke color',
    'captions.y': 'Subtitle Location', 'captions.background_opacity': 'Subtitle background opacity',
    title_overlay: 'Title overlay', 'title_overlay.text': 'Title text', 'title_overlay.size': 'Title font size',
    'title_overlay.position': 'Title position', 'title_overlay.background_style': 'Title background',
    'title_overlay.background_opacity': 'Title background opacity', request_id: 'Request ID'
  };
  type Draft = {
    moments: ReviewMoment[]; video?: Heatmap['video']; picked: string[]; seconds: number; layout: Layout; captionMode?: string;
    fontId: string; color: string; size: number; effect?: Effect; pending?: { payload: string; id: string };
    title?: Title; subtitlePosition?: Position; subtitleOpacity?: number;
    aspect?: Aspect; padding?: number; limit?: number; stroke?: string; strokeWidth?: number;
    whisperModel?: string; followSpeaker?: boolean; trackingMode?: TrackingMode; activeColor?: string;
  };

  let {
    sourceId, watchUrl, proxyUrl, mediaReady, mediaDuration, hasAudio, transcript,
    localMode = false, workspace = false, sourcePending = false, prepareReference, onGenerated
  }: {
    sourceId?: string;
    watchUrl?: string;
    proxyUrl?: string;
    mediaReady: boolean;
    mediaDuration: number;
    hasAudio: boolean;
    transcript?: Transcript;
    localMode?: boolean;
    workspace?: boolean;
    sourcePending?: boolean;
    prepareReference?: () => Promise<string>;
    onGenerated: () => Promise<void>;
  } = $props();

  let moments = $state<ReviewMoment[]>([]);
  let video = $state<Heatmap['video']>();
  let picked = $state<string[]>([]);
  let seconds = $state(45);
  let layout = $state<ManualLayout>('center');
  let autoFraming = $state(true);
  let trackingMode = $state<TrackingMode>('auto');
  let aspect = $state<Aspect>('9:16');
  let padding = $state(0);
  let limit = $state(10);
  let searchMode = $state<'heatmap' | 'manual'>('heatmap');
  let captionChoice = $state<string>();
  let fontId = $state('builtin-nunito-black');
  let color = $state('#FFFFFF');
  let activeColor = $state('#F9DE68');
  let stroke = $state('#101116');
  let strokeWidth = $state<number | undefined>(5);
  let size = $state(56);
  let captionEffect = $state<Effect>(singleWordPop.effect);
  let singleWordIndex = $state(0);
  let subtitlePosition = $state<Position>('center');
  let subtitleOpacity = $state(0);
  let title = $state<Title>({ text: '', position: 'top', background_opacity: 0, background_style: 'compact', size: 36 });
  let first = $state('');
  let last = $state('');
  let heatmapStatus = $state<Heatmap['status']>();
  let transcripts = $state<Transcript[]>([]);
  let fonts = $state<Schema['LibraryView'][]>([]);
  let asrAvailable = $state(false);
  let asrModels = $state<string[]>(['tiny', 'base', 'small', 'medium', 'large-v3']);
  let whisperModel = $state('medium');
  let localAsrModel = $state<string | null>(null);
  let busy = $state('');
  let error = $state('');
  let message = $state('');
  let pending = $state<Draft['pending']>();
  let previewKey = $state<string>();
  const previewItem = $derived(moments.find((item) => key(item) === previewKey));
  let restored = $state(false);
  let clipStylingOpen = $state(false);
  let subtitleStylingOpen = $state(false);
  let active = true;
  const key = (item: Range) => `${item.start_ms}-${item.end_ms}`;
  const hasLocalMediaLayout = $derived(mediaReady || localMode);
  const youtubeClipMode = $derived(!hasLocalMediaLayout);
  const captionMode = $derived(captionChoice ?? (asrAvailable && (youtubeClipMode || hasAudio) ? 'auto' : 'off'));
  const scanFormId = $derived(!localMode && searchMode === 'heatmap' ? 'clipper-scan' : undefined);
  const thumbnail = $derived(watchUrl ? `https://i.ytimg.com/vi/${encodeURIComponent(new URL(watchUrl).searchParams.get('v') ?? '')}/mqdefault.jpg` : undefined);
  const selected = $derived(moments.filter((item) => picked.includes(key(item))));
  const outside = $derived(mediaReady && selected.some((item) => item.end_ms > mediaDuration));
  const split = $derived(layout === 'split-left' || layout === 'split-right');
  const tracking = $derived(autoFraming && !split);
  const captionY = $derived(captionEffect === 'animotion' && subtitlePosition === 'bottom'
    ? animotion.y : subtitleY[subtitlePosition]);
  const titleSize = $derived(title.size ?? (title.background_style === 'compact' ? 36 : 48));
  const versions = $derived(transcript && !transcripts.some((item) => item.id === transcript.id)
    ? [transcript, ...transcripts] : transcripts);
  const canGenerate = $derived(
    !busy && !!sourceId && selected.length > 0 && (
      youtubeClipMode
        ? !(captionMode === 'auto' && !asrAvailable)
        : (mediaReady && !outside && !(captionMode === 'auto' && (!asrAvailable || !hasAudio)))
    )
  );

  onMount(() => {
    subtitleStylingOpen = workspace && localMode;
    try {
      const saved = sourceId && sessionStorage.getItem(`clippo-generator-${sourceId}`);
      if (saved) {
        const draft = JSON.parse(saved) as Draft;
        ({ moments, picked, seconds, captionMode: captionChoice, fontId, color, size, pending } = draft);
        layout = draft.layout === 'auto' || draft.layout === 'person' ? 'center' : draft.layout;
        autoFraming = draft.followSpeaker ?? draft.layout === 'auto';
        trackingMode = draft.trackingMode ?? 'auto';
        video = draft.video;
        captionEffect = draft.effect ?? 'static';
        activeColor = draft.activeColor ?? '#F9DE68';
        title = draft.title ?? title;
        subtitlePosition = draft.subtitlePosition ?? 'bottom';
        subtitleOpacity = draft.subtitleOpacity ?? 0;
        aspect = draft.aspect ?? '9:16';
        padding = draft.padding ?? 0;
        limit = draft.limit ?? 10;
        stroke = draft.stroke ?? '#101116';
        strokeWidth = draft.strokeWidth;
        whisperModel = draft.whisperModel ?? whisperModel;
      }
    } catch {
      // Session storage may be unavailable in private contexts.
    }
    restored = true;
  });
  onDestroy(() => { active = false; });

  $effect(() => {
    if (hasLocalMediaLayout) clipStylingOpen = true;
  });

  async function loadRenderSettings(id: string | undefined, ready: boolean) {
    try {
      const [versions, library, speech] = await Promise.all([
        id && (!localMode || ready) ? api.transcripts(id).then((result) => result.items) : Promise.resolve([]),
        request<Schema['LibraryView'][]>('/library/fonts'),
        request<Schema['AsrStatusView']>('/providers/asr')
      ]);
      if (!active || id !== sourceId || ready !== mediaReady) return;
      transcripts = versions;
      fonts = library;
      asrAvailable = speech.available;
      asrModels = speech.models.length ? speech.models : asrModels;
      localAsrModel = speech.local_model ?? null;
      if (!asrModels.includes(whisperModel)) whisperModel = speech.default_model;
    } catch (cause) {
      if (active && id === sourceId && ready === mediaReady) error = errorMessage(cause);
    }
  }

  $effect(() => {
    if (restored) void loadRenderSettings(sourceId, mediaReady);
  });

  $effect(() => {
    if (!restored || !sourceId) return;
    const draft: Draft = {
      moments, video, picked, seconds, layout, captionMode: captionChoice, fontId, color, size, effect: captionEffect, pending,
      title, subtitlePosition, subtitleOpacity, aspect, padding, limit, stroke, strokeWidth, whisperModel,
      followSpeaker: autoFraming, trackingMode, activeColor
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

  $effect(() => {
    if (captionEffect !== singleWordPop.effect) return;
    singleWordIndex = 0;
    const timer = window.setInterval(() => {
      singleWordIndex = (singleWordIndex + 1) % singleWordSample.length;
    }, 620);
    return () => window.clearInterval(timer);
  });

  function chooseCaptionEffect(effect: Effect) {
    captionEffect = effect;
    if (effect === singleWordPop.effect) subtitlePosition = 'center';
    if (effect !== 'animotion') return;
    fontId = animotion.font_id;
    color = animotion.fill;
    activeColor = animotion.active;
    stroke = animotion.stroke;
    strokeWidth = animotion.stroke_width;
    size = animotion.size;
    subtitleOpacity = animotion.background_opacity;
    subtitlePosition = 'bottom';
  }

  async function perform(action: string, work: () => Promise<void>) {
    if (busy) return;
    busy = action;
    error = message = '';
    try { await work(); }
    catch (cause) {
      if (!active) return;
      error = cause instanceof ApiError && cause.fields.length
        ? cause.fields.map(({ location, message }) => {
            const [, ...path] = location;
            const [field, index, trimField] = path;
            if (field === 'clips' && typeof index === 'number') {
              const label = typeof trimField === 'string' ? fieldLabels[trimField] : undefined;
              return `Moment ${index + 1}${label ? ` · ${label}` : ''} — ${message}`;
            }
            const name = path.join('.');
            const label = fieldLabels[name] ?? (name ? name.replaceAll('_', ' ') : 'Request');
            return `${label} — ${message}`;
          }).join('\n')
        : errorMessage(cause);
    }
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

  function normalizeTime(which: 'first' | 'last') {
    const raw = which === 'first' ? first : last;
    const parsed = parseTimestamp(raw);
    if (parsed === null) return;
    const formatted = formatTimestampInput(parsed);
    if (which === 'first') first = formatted;
    else last = formatted;
  }

  function addManual(event: SubmitEvent) {
    event.preventDefault();
    const startSec = parseTimestamp(first);
    const endSec = parseTimestamp(last);
    if (startSec === null || endSec === null) {
      error = 'Enter a valid start and end time (e.g. 23:48, 2348, or 1.5).';
      return;
    }
    first = formatTimestampInput(startSec);
    last = formatTimestampInput(endSec);
    if (endSec - startSec < .1) {
      error = 'Enter an end timestamp at least 0.1 seconds after the start.';
      return;
    }
    const start = Math.round(startSec * 1000);
    const end = Math.round(endSec * 1000);
    void perform('range', async () => {
      if (!localMode && !sourceId && !(await prepareReference?.())) return;
      const duration = mediaDuration || 14_400_000;
      if (end > duration) throw new Error('Choose a timestamp within the source duration.');
      const localPadding = localMode ? padding * 1000 : 0;
      addMoment({
        name: 'Manual moment', start_ms: Math.max(0, start - localPadding),
        end_ms: Math.min(duration, end + localPadding)
      });
      first = last = '';
    });
  }

  function toggle(item: Range, checked: boolean) {
    const id = key(item);
    picked = checked ? [...picked, id] : picked.filter((value) => value !== id);
  }

  async function captionTranscript(id: string, mode: string) {
    if (mode !== 'auto') return mode;
    const chosenModel = whisperModel;
    let job = await send<Job>('POST', `/sources/${id}/transcribe`, { model: chosenModel });
    while (active && ['queued', 'running', 'cancel_requested'].includes(job.state)) {
      message = `Preparing automatic subtitles (${chosenModel}, auto-detect language)…`;
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (!active) return '';
      job = await request<Job>(`/jobs/${job.id}`);
    }
    if (job.state !== 'succeeded') throw new Error(job.error ?? 'Automatic subtitles did not finish.');
    transcripts = (await api.transcripts(id)).items;
    const expectedName = localAsrModel && chosenModel === localAsrModel ? 'Offline transcription' : `Whisper (${chosenModel})`;
    const automatic = transcripts.find((item) => item.name === expectedName)
      ?? transcripts.find((item) => item.name === 'Offline transcription');
    if (!automatic) throw new Error('The speech model did not return a subtitle transcript.');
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
    if (!canGenerate || !sourceId) return;
    const id = sourceId;
    void perform('generate', async () => {
      const clips = selected.map(({ name, start_ms, end_ms }, index) => ({
        name: `${name} ${index + 1}`, start_ms, end_ms
      }));
      const baseTitle = title.text.trim() ? { ...title, text: title.text.trim() } : null;
      const crop: Pick<Generation, 'layout' | 'speaker_fallback'> = tracking ? { layout: trackingMode } : { layout };
      if (tracking && (layout === 'left' || layout === 'right')) crop.speaker_fallback = layout;
      const captionBase = {
        font_id: fontId || null, fill: color, size,
        effect: captionEffect, active: activeColor, stroke, stroke_width: strokeWidth ?? null,
        y: captionY, max_words: captionEffect === 'animotion' ? animotion.max_words : 5,
        offset_ms: 0, background_opacity: subtitleOpacity
      };
      if (youtubeClipMode) {
        const ytValues: Omit<Schema['YouTubeClipInput'], 'request_id'> = {
          clips, ...crop, aspect, title_overlay: baseTitle,
          captions: captionMode === 'off'
            ? null
            : captionMode === 'auto'
              ? { ...captionBase, whisper_model: whisperModel }
              : { ...captionBase, transcript_id: captionMode }
        };
        const payload = JSON.stringify({ route: 'youtube-clips', ...ytValues });
        if (pending?.payload !== payload) pending = { payload, id: crypto.randomUUID() };
        const exports = await send<Schema['ExportView'][]>('POST', `/sources/${id}/youtube/clips`, {
          ...ytValues, request_id: pending.id
        });
        pending = undefined;
        message = `${exports.length} ${exports.length === 1 ? 'clip' : 'clips'} queued for download & render. Track progress in Exports.`;
        await onGenerated();
        return;
      }
      const transcriptId = captionMode === 'off' ? '' : await captionTranscript(id, captionMode);
      if (!active) return;
      const values: Generation = {
        clips, ...crop, aspect,
        title_overlay: baseTitle,
        captions: transcriptId ? { ...captionBase, transcript_id: transcriptId } : null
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

{#snippet captionSample(scale: number)}
  <span class={['caption-sample', captionEffect]}
    style:color={color} style:font-family={previewFont || 'sans-serif'}
    style:font-size={`${size * scale}px`}
    style:--ink-stroke={stroke}
    style:--ink-active={activeColor}
    style:--ink-outline={`${2 * (strokeWidth ?? Math.max(1, Math.floor(size / 19))) * scale}px`}>
    {#if captionEffect === 'animotion'}
      <span>Ini</span> <span class="active-word" style:color={activeColor}>contohnya</span>
    {:else if captionEffect === 'word-highlight'}
      <span>Ini</span> <span style:color={activeColor}>contohnya</span>
    {:else if captionEffect === 'word-pop'}
      <span>Ini</span> <span class="pop-word">contohnya</span>
    {:else if captionEffect === singleWordPop.effect}
      {#key singleWordIndex}
        <span class="single-pop-word">{singleWordSample[singleWordIndex]}</span>
      {/key}
    {:else if captionEffect === 'word-reveal'}
      <span>Ini</span> <span>contohnya</span> <span class="pending-word">nanti</span>
    {:else if captionEffect === 'typewriter'}
      <span>Ini</span> <span style:color={activeColor}>con</span><span class="pending-word">tohnya</span>
    {:else if captionEffect === 'highlight-box'}
      <span>Ini</span> <span class="boxed-word">contohnya</span>
    {:else}
      <span>Ini contohnya</span>
    {/if}
  </span>
{/snippet}

{#snippet previewTitle(fontSize: string)}
  {#if title.background_style === 'compact'}
    <span class="compact-title-text" style:font-size={fontSize}
      style:background-color={`rgb(0 0 0 / ${title.background_opacity}%)`}>
      <span class="compact-title-words">{title.text}</span>
    </span>
  {:else}
    <span class="full-title-text" style:font-size={fontSize}
      style:background-color={`rgb(0 0 0 / ${title.background_opacity}%)`}>{title.text}</span>
  {/if}
{/snippet}

{#snippet ratioField()}
  <div class="field">
    <label for="generator-aspect">Ratio</label>
    <select id="generator-aspect" name="aspect" bind:value={aspect} disabled={!!busy} aria-describedby="generator-aspect-help">
      <option value="9:16">9:16 (Shorts)</option><option value="16:9">16:9</option>
      <option value="1:1">1:1</option><option value="4:5">4:5</option>
    </select>
    <span id="generator-aspect-help" class="field-help">Output frame shape. 9:16 fits Shorts, Reels, and TikTok.</span>
  </div>
{/snippet}

{#snippet manualFields()}
  <form class="actions moment-actions" onsubmit={addManual}>
    <label class="field"><span>Start time</span>
      <input type="text" inputmode="decimal" placeholder="e.g. 23:48 or 2348" required
        bind:value={first} onblur={() => normalizeTime('first')} disabled={!!busy || sourcePending} />
    </label>
    <label class="field"><span>End time</span>
      <input type="text" inputmode="decimal" placeholder="e.g. 24:30 or 2430" required
        bind:value={last} onblur={() => normalizeTime('last')} disabled={!!busy || sourcePending} />
    </label>
    <button type="submit" class="button" disabled={!!busy || sourcePending}>Add moment</button>
  </form>
{/snippet}

{#snippet momentList()}
  <ul class="moment-list" aria-label="Available moments">
    {#each moments as item (key(item))}
      <li class="moment">
        {#if !hasLocalMediaLayout && thumbnail}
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
        <label class="moment-label">
          <input type="checkbox" checked={picked.includes(key(item))} disabled={!!busy || (!picked.includes(key(item)) && picked.length >= 10)}
            onchange={(event) => toggle(item, event.currentTarget.checked)} />
          {@render momentTime()}
        </label>
        {#if proxyUrl || watchUrl}
          <div class="actions moment-links">
            {#if !hasLocalMediaLayout && item.score !== undefined}
              <span class="score" aria-label="Most Replayed score {item.score.toFixed(2)}">{item.score.toFixed(2)}</span>
            {/if}
            <button type="button" class="button compact"
              aria-pressed={previewKey === key(item)}
              disabled={!!proxyUrl && item.end_ms > mediaDuration}
              onclick={() => { previewKey = previewKey === key(item) ? undefined : key(item); }}>
              {previewKey === key(item) ? 'Hide' : 'Preview'}
            </button>
            {#if watchUrl}
              <a class="button compact" href={youtubeTimestamp(watchUrl, item.start_ms)} target="_blank" rel="noopener noreferrer"
                aria-label="Open moment on YouTube">YouTube ↗</a>
              <button type="button" class="button compact" aria-label="Copy timestamp" title="Copy timestamp link"
                onclick={() => copyTimestamp(item)}>Copy</button>
            {/if}
          </div>
        {/if}
      </li>
    {/each}
  </ul>
{/snippet}

{#snippet layoutPreview()}
  <div class={['preview', { split: layout === 'split-left' || layout === 'split-right' }]} style:aspect-ratio={aspect.replace(':', ' / ')} aria-label="Layout preview">
    <span>{aspect}</span>
    {#if layout === 'split-left' || layout === 'split-right'}<span class="facecam">Facecam · {layout === 'split-left' ? 'left' : 'right'}</span>{/if}
    {#if title.text.trim()}
      <div class="title-preview" style:top={`${titleTop[title.position]}%`}>
        {@render previewTitle(`${titleSize / 7.2}cqw`)}
      </div>
    {/if}
    {#if captionMode !== 'off'}
      <span class="sample" style:top={`${captionY * 100}%`}
        style:background-color={`rgb(0 0 0 / ${subtitleOpacity}%)`}>{@render captionSample(1 / 7)}</span>
    {/if}
  </div>
{/snippet}

{#snippet segmentPreview()}
  {#if previewItem && (proxyUrl || watchUrl)}
    <section class="inline-preview" aria-label="Segment preview player">
      <div class="section-header">
        <strong class="mono">{timecode(previewItem.start_ms)} → {timecode(previewItem.end_ms)}</strong>
        <div class="actions">
          {#if watchUrl}
            <a class="button compact" href={youtubeTimestamp(watchUrl, previewItem.start_ms)} target="_blank" rel="noopener noreferrer">Open on YouTube ↗</a>
          {/if}
          <button type="button" class="button compact" onclick={() => { previewKey = undefined; }}>Close</button>
        </div>
      </div>
      {#key `${proxyUrl ?? watchUrl}:${previewKey}`}
        <SegmentPreview startMs={previewItem.start_ms} endMs={previewItem.end_ms} {proxyUrl} {watchUrl} />
      {/key}
    </section>
  {/if}
{/snippet}

<section id="youtube-generator" class={['generator', { 'reference-review': !hasLocalMediaLayout }]}
  aria-label={localMode ? 'Local clip generator' : mediaReady ? 'YouTube clip generator' : 'YouTube timestamp review'}>
  {#if !localMode && searchMode === 'heatmap'}
    <form id="clipper-scan" class="scan-form-anchor" onsubmit={find}></form>
  {/if}

  <section class="pane form-pane stack">
    {#if !hasLocalMediaLayout && watchUrl}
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
    {:else if hasLocalMediaLayout}
      <div class="section-header">
        <h2>{localMode ? 'Clip ranges' : 'Find moments'}</h2>
        {#if watchUrl}
          <a class="button compact" href={watchUrl} target="_blank" rel="noopener noreferrer">Watch source on YouTube</a>
        {/if}
      </div>
    {/if}

    {#if localMode}
      {@render manualFields()}
      {#if moments.length}{@render momentList()}{@render segmentPreview()}{/if}
      <div class="preview-row">
        {@render layoutPreview()}
        {@render ratioField()}
      </div>
    {:else}
      <div class="form-row row-2">
        <div class="field">
          <label for="scan-mode">Mode</label>
          <select id="scan-mode" name="mode" bind:value={searchMode} disabled={!!busy} aria-describedby="scan-mode-help">
            <option value="heatmap">Scan heatmap (Most Replayed)</option>
            <option value="manual">Custom start/end</option>
          </select>
          <span id="scan-mode-help" class="field-help">Scan finds the most replayed moments. Custom uses times you enter.</span>
        </div>
        {@render ratioField()}
      </div>

      {#if searchMode === 'manual'}
        {@render manualFields()}
      {/if}

      {#if hasLocalMediaLayout && moments.length}
        {@render momentList()}
        {@render segmentPreview()}
      {/if}

      {#if hasLocalMediaLayout}
        <div class="preview-strip">
          {@render layoutPreview()}
          <p class="field-help">Live framing preview for exported clips from the attached local MP4.</p>
        </div>
      {/if}
    {/if}

    <div class="form-row row-3">
      <div class="field">
        <label for="generator-crop">Crop</label>
        <select id="generator-crop" name="layout" bind:value={layout} disabled={!!busy} aria-describedby="generator-crop-help">
          <option value="center">Center</option>
          <option value="left">Left</option>
          <option value="right">Right</option>
          <option value="split-left">Split · left facecam</option>
          <option value="split-right">Split · right facecam</option>
        </select>
        <button type="button" class="button compact speaker-toggle" role="switch" aria-checked={tracking}
          aria-label="Auto framing" aria-describedby="generator-crop-help" disabled={!!busy || split}
          onclick={() => { autoFraming = !autoFraming; }}>
          <span>Auto framing</span><span aria-hidden="true">{tracking ? 'On' : 'Off'}</span>
        </button>
        {#if tracking}
          <label for="generator-tracking-mode">Tracking mode</label>
          <select id="generator-tracking-mode" bind:value={trackingMode} disabled={!!busy}>
            <option value="auto">Follow speaker</option>
            <option value="person">Follow person</option>
          </select>
        {/if}
        <span id="generator-crop-help" class="field-help">
          {split ? 'Split puts gameplay above the facecam.' : autoFraming
            ? (trackingMode === 'person' ? 'Follows one person by visual movement.' : 'Switches focus between visible speakers.')
              + ' Uses the selected crop until a face is found.'
            : 'Keeps the crop fixed for the whole clip.'}
        </span>
      </div>
      <div class="field">
        <label for="generator-padding">Padding (s)</label>
        <input id="generator-padding" name="padding" form={scanFormId} type="number" min="0" max="30" required
          bind:value={padding} disabled={!!busy} aria-describedby="generator-padding-help" />
        <span id="generator-padding-help" class="field-help">Extra seconds before and after each moment so clips do not cut abruptly.</span>
      </div>
      <div class="field">
        <label for="generator-limit">Max clips</label>
        <input id="generator-limit" name="limit" form={scanFormId} type="number" min="1" max="10" required
          bind:value={limit} disabled={!!busy || localMode} aria-describedby="generator-limit-help" />
        <span id="generator-limit-help" class="field-help">
          {localMode ? 'Applies to heatmap scans. Local mode renders checked moments.' : 'How many moments to return from the heatmap (up to 10).'}
        </span>
      </div>
    </div>

    <details class="styling-panel" bind:open={clipStylingOpen}>
      <summary>Title &amp; subtitles</summary>
      <div class="stack styling-content">
        {#if youtubeClipMode}
          <div class="preview-strip">
            {@render layoutPreview()}
            <p class="field-help">Layout preview for the selected output ratio.</p>
          </div>
        {/if}
        <div class="form-row row-3">
          <div class="field">
            <label for="generator-subtitle">Subtitle</label>
            <select id="generator-subtitle" name="subtitle" bind:value={() => captionMode, (value) => { captionChoice = value; }}
              disabled={!!busy} aria-describedby="generator-subtitle-help">
              <option value="off">Off</option>
              <option value="auto" disabled={!asrAvailable}>Automatic · local Whisper</option>
              {#each versions as version (version.id)}<option value={version.id}>{version.name}</option>{/each}
            </select>
            <span id="generator-subtitle-help" class="field-help">{youtubeClipMode
              ? 'Automatic subtitles transcribe the audio of each selected YouTube segment.'
              : 'When enabled, captions are burned into exported MP4 clips.'}</span>
          </div>
          <div class="field">
            <label for="generator-whisper-model">Model (Whisper)</label>
            <select id="generator-whisper-model" name="whisper_model" bind:value={whisperModel} disabled={!!busy || !asrAvailable || captionMode !== 'auto'}
              aria-describedby="generator-whisper-help">
              {#each asrModels as model (model)}
                <option value={model}>{localAsrModel && model === localAsrModel ? `${model} (local)` : model}</option>
              {/each}
            </select>
            <span id="generator-whisper-help" class="field-help">
              {#if asrAvailable}
                Auto-detects language and downloads the selected model on first run (cached locally). Larger models are more accurate but heavier.
              {:else}
                Install faster-whisper (restart via ./scripts/dev.sh) to enable automatic subtitles.
              {/if}
            </span>
          </div>
          <div class="field">
            <label for="generator-font">Font Subtitle</label>
            <select id="generator-font" name="font_id" bind:value={fontId} disabled={!!busy} aria-describedby="generator-font-help">
              <option value="">Default</option>
              {#each fonts as font (font.id)}<option value={font.id}>{font.name}</option>{/each}
            </select>
            <span id="generator-font-help" class="field-help">Includes Fredoka, Nunito, Montserrat, Plus Jakarta Sans, and Roboto. Drop extra .ttf/.otf into apps/backend/clippo/fonts/.</span>
          </div>
        </div>

        <div class="field">
          <label for="generator-subtitle-location">Subtitle Location</label>
          <select id="generator-subtitle-location" name="subtitle_position" bind:value={subtitlePosition} disabled={!!busy} aria-describedby="generator-subtitle-location-help">
            <option value="top">Top</option>
            <option value="center">Center</option>
            <option value="bottom">Bottom</option>
          </select>
          <span id="generator-subtitle-location-help" class="field-help">Bottom feels natural for Shorts. Center sits more prominently on screen.</span>
        </div>

        <div class="disclosures">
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
              <label class="field"><span>Title background</span>
                <select value={title.background_style ?? 'full'} disabled={!!busy}
                  onchange={(event) => { title.background_style = event.currentTarget.value as Title['background_style']; }}>
                  <option value="compact">Compact strip</option><option value="full">Full width</option>
                </select>
              </label>
              <label class="field"><span>Title font size ({titleSize}px)</span>
                <input type="range" min="12" max="96" value={titleSize} disabled={!!busy}
                  oninput={(event) => { title.size = event.currentTarget.valueAsNumber; }} />
              </label>
              {#if title.text.trim()}
                <div class="title-demo full-width" role="img" aria-label="Title style preview">
                  {@render previewTitle(`${titleSize * .55}px`)}
                </div>
              {/if}
              <div class="actions">
                <button class="button compact" type="button" disabled={!!busy}
                  onclick={() => { title.position = 'center'; title.background_opacity = 60; }}>Use center strip</button>
              </div>
            </div>
          </details>

          <details class="disclosure" bind:open={subtitleStylingOpen}>
            <summary>Subtitle styling</summary>
            <div class="subtitle-fields">
              {#if !asrAvailable}<p class="field-help">Restart via ./scripts/dev.sh to install faster-whisper for automatic subtitles, or import a transcript.</p>{/if}
              <label class="field"><span id="generator-captionEffect-label">Caption style</span>
                <select aria-labelledby="generator-captionEffect-label" value={captionEffect} disabled={!!busy}
                  onchange={(event) => chooseCaptionEffect(event.currentTarget.value as Effect)}>
                  <option value="animotion">Animotion</option>
                  <option value="static">Static</option>
                  <option value="word-highlight">Word highlight</option>
                  <option value="word-pop">Word pop</option>
                  <option value={singleWordPop.effect}>Single Word Pop</option>
                  <option value="word-reveal">Word reveal</option>
                  <option value="typewriter">Typewriter</option>
                  <option value="highlight-box">Highlight box</option>
                </select>
              </label>
              <label class="field"><span>Subtitle background opacity ({subtitleOpacity}%)</span>
                <input type="range" min="0" max="100" bind:value={subtitleOpacity} disabled={!!busy} />
              </label>
              <label class="field"><span>Active word color</span><input type="color" bind:value={activeColor} disabled={!!busy} /></label>
              <label class="field"><span>Stroke color</span><input type="color" bind:value={stroke} disabled={!!busy} /></label>
              <label class="field"><span>Stroke width (px)</span>
                <input type="number" min="0" max="12" bind:value={strokeWidth} placeholder="Auto" disabled={!!busy} />
              </label>
              <div class="caption-demo full-width" role="img" aria-label="Subtitle style preview"
                style:background-color={`rgb(0 0 0 / ${subtitleOpacity}%)`}>
                {@render captionSample(.55)}
              </div>
              <div class="actions">
                <label class="field"><span>Text color</span><input type="color" bind:value={color} disabled={!!busy} /></label>
                <label class="field"><span>Font size</span><input type="range" min="16" max="144" bind:value={size} disabled={!!busy} /></label>
              </div>
            </div>
          </details>
        </div>
      </div>
    </details>

    {#if !localMode && searchMode === 'heatmap'}
      <div class="disclosures">
        <details class="disclosure">
          <summary>Clip length ({seconds}s)</summary>
          <div class="subtitle-fields">
            <label class="field"><span>Clip length (s)</span>
              <input form={scanFormId} type="number" min="15" max="180" required bind:value={seconds} disabled={!!busy} />
            </label>
          </div>
        </details>
        <details class="disclosure">
          <summary>Add timestamp</summary>
          {@render manualFields()}
        </details>
      </div>
    {/if}

    {#if heatmapStatus === 'no_markers'}
      <p class="muted">No Most Replayed moments were available. Add a custom timestamp instead.</p>
    {:else if heatmapStatus === 'unavailable'}
      <p class="muted">YouTube timing data could not be reached. Try again or add a custom timestamp.</p>
    {/if}

    {#if message}<p class="notice feedback" role="status">{message}</p>{/if}
    {#if error}<p class="notice error feedback" role="alert">{error}</p>{/if}

    <div class="action-bar" aria-label="Generation controls">
      <div class="action-buttons">
        {#if !localMode && searchMode === 'heatmap'}
          <button type="submit" form="clipper-scan" class="button" disabled={!!busy}>{busy === 'find' ? 'Scanning…' : 'Scan heatmap'}</button>
        {/if}
        <button type="button" class="button primary" onclick={generate} disabled={!canGenerate}>
          {busy === 'generate' ? 'Preparing clips…' : 'Generate clips'}
        </button>
        {#if !hasLocalMediaLayout}
          <div class="ratio-guide" role="img" aria-label={`${aspect} aspect ratio guide`}>
            <span style:aspect-ratio={aspect.replace(':', ' / ')}></span>
            <p class="field-help">{aspect} framing guide</p>
          </div>
        {/if}
      </div>
      <p class="field-help action-help">
        {#if youtubeClipMode}
          {#if selected.length}
            {selected.length} {selected.length === 1 ? 'moment' : 'moments'} selected. Generate clips downloads each segment with yt-dlp and exports MP4s.
          {:else}
            Scan heatmap or add a timestamp, then select moments to download and render clips.
          {/if}
        {:else if localMode && !mediaReady}
          Import a video to render clips.
        {:else if outside}
          Deselect moments beyond the video’s duration.
        {:else if captionMode === 'auto' && !hasAudio}
          Automatic subtitles need audio.
        {:else if picked.length}
          {picked.length} {picked.length === 1 ? 'moment' : 'moments'} selected for export.
        {:else}
          Select at least one moment to generate clips.
        {/if}
      </p>
    </div>
  </section>

  {#if !hasLocalMediaLayout}
    <section class="panel segment-panel" aria-label="Segments">
      <div class="section-header">
        <h2>Segments</h2>
        <span class="field-help">{moments.length} {moments.length === 1 ? 'segment' : 'segments'}</span>
      </div>
      {@render segmentPreview()}
      {#if moments.length}
        {@render momentList()}
      {:else}
        <p class="field-help">Scan for Most Replayed moments or enter a time range.</p>
      {/if}
    </section>
  {/if}
</section>

<style>
  .generator {
    display: grid; grid-template-columns: minmax(0, 1fr); margin-block-end: .85rem;
    border: 1px solid var(--border); border-radius: .85rem; background: var(--panel);
  }
  .generator.reference-review { border: 0; background: transparent; gap: .75rem; }
  .reference-review .form-pane { border: 1px solid #40354e; border-radius: .85rem; background: #171424; }
  .segment-panel { border: 1px solid #40354e; border-radius: .85rem; background: #171424; }
  .scan-form-anchor { display: none; }
  .pane { min-inline-size: 0; padding: 1.1rem; gap: .95rem; }
  .reference-source {
    display: grid; grid-template-columns: minmax(5rem, 8rem) minmax(0, 1fr); gap: .75rem; align-items: center;
    padding: .6rem; border: 1px solid #40354e; border-radius: .68rem; background: #110f1e;
  }
  .reference-source img { display: block; inline-size: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: .48rem; }
  .reference-source h2 { overflow-wrap: anywhere; }
  .source-link { color: var(--accent); font-size: .8rem; display: inline-block; margin-block-start: .25rem; }
  .source-link:hover { text-decoration: underline; }
  .form-row { display: grid; gap: .8rem .75rem; align-items: start; }
  .row-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .row-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .field > label { font-size: .86rem; font-weight: 600; }
  .field > .field-help { font-size: .78rem; line-height: 1.35; }
  .speaker-toggle { display: flex; justify-content: space-between; gap: .5rem; }
  .speaker-toggle[aria-checked="true"] { border-color: var(--accent); color: var(--accent); }
  .field input:disabled { color: var(--muted); opacity: .65; }
  .preview-row { display: grid; grid-template-columns: 4.5rem minmax(0, 1fr); gap: .85rem; align-items: center; }
  .preview-strip { display: grid; grid-template-columns: 3.75rem minmax(0, 1fr); gap: .75rem; align-items: center; }
  .preview {
    inline-size: 100%; aspect-ratio: 9 / 16; position: relative; display: grid; place-items: center; overflow: clip;
    border-radius: .55rem; border: 1px solid var(--border); background: #101116; font-size: .7rem;
    container-type: inline-size;
  }
  .preview.split { align-content: start; padding-block-start: .35rem; }
  .facecam { position: absolute; inset-block-end: 0; block-size: 25%; inline-size: 100%; display: grid; place-items: center; background: #303246; font-size: .55rem; text-align: center; }
  .title-preview, .sample {
    position: absolute; inset-inline: 0; font-weight: 700; text-align: center; line-height: 1.05;
  }
  .title-preview {
    display: grid; place-items: center; block-size: 11%; overflow: clip; font-weight: 400;
  }
  .title-demo { display: grid; place-items: center; min-block-size: 3rem; background: var(--field); color: white; }
  .full-title-text {
    display: grid; place-items: center; inline-size: 100%; block-size: 100%; padding: .2em .4em;
    text-align: center; overflow-wrap: anywhere;
  }
  .sample { transform: translateY(-50%); padding: .12rem .15rem; }
  .caption-demo { padding: .85rem; text-align: center; overflow: hidden; }
  .caption-sample {
    line-height: 1.1; font-weight: 400; paint-order: stroke fill;
    -webkit-text-stroke: var(--ink-outline) var(--ink-stroke);
  }
  .caption-sample.animotion { text-shadow: .07em .11em var(--ink-stroke); }
  .active-word { display: inline-block; transform: scale(1.1); }
  .pop-word { display: inline-block; transform: scale(1.15); }
  .single-pop-word { display: inline-block; animation: single-word-pulse 220ms linear; }
  @keyframes single-word-pulse {
    0%, 100% { transform: scale(1); }
    50% { transform: scale(1.22); }
  }
  @media (prefers-reduced-motion: reduce) {
    .single-pop-word { animation: none; }
  }
  .pending-word { opacity: .2; }
  .boxed-word {
    display: inline-block; padding: .08em .22em; border-radius: .2em;
    background: var(--ink-active);
  }
  .moment-actions { justify-content: start; align-items: end; }
  .moment-actions .field { flex: 1 1 8rem; max-inline-size: 12rem; }
  .moment-list { list-style: none; margin: 0; padding: 0; max-block-size: 13rem; overflow: auto; scrollbar-width: thin; scrollbar-color: #55586a transparent; scrollbar-gutter: stable; }
  .moment { display: flex; justify-content: space-between; align-items: center; gap: .5rem; padding: .42rem .4rem .42rem 0; border-block-start: 1px solid var(--border); }
  .moment-label { display: flex; align-items: center; gap: .45rem; min-inline-size: 0; font-size: .84rem; }
  .moment small { display: block; }
  .moment-label strong { overflow-wrap: anywhere; }
  .moment-links { flex-shrink: 0; }
  .segment-panel .section-header { margin-block-end: .6rem; }
  .inline-preview {
    margin-block-end: .75rem; padding: .6rem; border: 1px solid #40354e;
    border-radius: .65rem; background: #110f1e;
  }
  .segment-panel .moment-list { display: grid; gap: .45rem; max-block-size: min(43vh, 27rem); }
  .segment-panel .moment {
    display: grid; grid-template-columns: clamp(4.25rem, 16%, 7rem) minmax(0, 1fr) auto; gap: .65rem;
    padding: .45rem; border: 1px solid #40354e; border-radius: .65rem; background: #110f1e;
  }
  .segment-panel .moment:has(:focus-visible), .segment-panel .moment:hover { border-color: #8c6abb; }
  .segment-thumbnail { position: relative; overflow: clip; border-radius: .45rem; background: var(--field); }
  .segment-thumbnail img { inline-size: 100%; aspect-ratio: 16 / 9; object-fit: cover; display: block; }
  .segment-thumbnail span {
    position: absolute; inset: auto auto .2rem .2rem; padding: .08rem .25rem;
    background: #000c; border-radius: .25rem; font-size: .65rem;
  }
  .score { color: var(--accent); padding: .12rem .38rem; border: 1px solid #66507e; border-radius: 1rem; font-size: .74rem; }
  .styling-panel { padding: .65rem .75rem; border: 1px solid var(--border); border-radius: .65rem; }
  .styling-panel > summary { cursor: pointer; font-size: .9rem; font-weight: 650; }
  .styling-content { margin-block-start: .75rem; }
  .disclosures { display: flex; flex-direction: column; gap: .3rem; padding-block-start: .25rem; border-block-start: 1px solid var(--border); }
  .disclosure { min-inline-size: 0; font-size: .85rem; }
  .disclosure summary { cursor: pointer; padding-block: .28rem; font-weight: 620; }
  .disclosure form, .subtitle-fields { margin-block-start: .55rem; }
  .subtitle-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem; }
  .subtitle-fields > p, .subtitle-fields > .actions, .subtitle-fields > .full-width { grid-column: 1 / -1; }
  .subtitle-fields > .actions { justify-content: start; }
  .feedback { margin: 0; }
  .action-bar { display: flex; flex-direction: column; gap: .5rem; padding-block-start: .75rem; border-block-start: 1px solid var(--border); }
  .feedback.error { white-space: pre-line; }
  .action-buttons { display: flex; align-items: center; flex-wrap: wrap; gap: .6rem; }
  .ratio-guide { display: flex; align-items: center; gap: .45rem; color: var(--muted); }
  .ratio-guide span { block-size: 1.5rem; border: 1px solid var(--accent); border-radius: .2rem; }
  .action-help { font-size: .8rem; line-height: 1.35; }
  @media (max-width: 720px) {
    .row-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .row-3 > :last-child { grid-column: 1 / -1; }
  }
  @media (max-width: 520px) {
    .pane { padding: .85rem; }
    .row-2, .row-3, .subtitle-fields { grid-template-columns: minmax(0, 1fr); }
    .row-3 > :last-child { grid-column: auto; }
    .segment-panel .moment { grid-template-columns: 4.5rem minmax(0, 1fr); }
    .segment-panel .moment-links { grid-column: 2; justify-content: start; }
    .segment-thumbnail { grid-row: span 2; }
    .moment-list { max-block-size: 10rem; }
  }
</style>

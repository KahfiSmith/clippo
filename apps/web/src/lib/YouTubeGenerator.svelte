<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import type { components } from './api/schema';
  import { api, ApiError, errorMessage, request, send, type Job, type Transcript } from './api/client';
  import { formatTimestampInput, parseTimestamp, timecode, youtubeTimestamp } from './format';
  import { animotion, singleWordPop } from './captionPresets';
  import CancelJobButton from './CancelJobButton.svelte';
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
  type Effect = NonNullable<NonNullable<Generation['captions']>['effect']>;
  type Title = NonNullable<Generation['title_overlay']>;
  type TitlePosition = Title['position'];
  type Position = Exclude<TitlePosition, 'lower'>;
  type WhisperLanguage = '' | NonNullable<Schema['TranscribeInput']['language']>;
  const positions: { value: Position; label: string }[] = [
    { value: 'top', label: 'Top' }, { value: 'center', label: 'Center' }, { value: 'bottom', label: 'Bottom' }
  ];
  const titlePositions: { value: TitlePosition; label: string }[] = [
    ...positions.slice(0, 2), { value: 'lower', label: 'Lower' }, ...positions.slice(2)
  ];
  const defaultTitlePlacement = { position: 'lower', background_opacity: 50 } satisfies Pick<Title, 'position' | 'background_opacity'>;
  const captionStyles = {
    animotion: 'Animotion', static: 'Static', 'word-highlight': 'Word highlight', 'word-pop': 'Word pop',
    [singleWordPop.effect]: 'Single Word Pop', 'word-reveal': 'Word reveal', typewriter: 'Typewriter',
    'highlight-box': 'Highlight box'
  } satisfies Record<Effect, string>;
  const subtitleY: Record<Position, number> = { top: .16, center: singleWordPop.y, bottom: .78 };
  const singleWordSample = ['Ini', 'baru', 'mulai.'];
  const defaultMaxClips = 1;
  const titleTop: Record<TitlePosition, number> = { top: 8, center: 44.5, lower: 62, bottom: 81 };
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
    whisperModel?: string; whisperLanguage?: WhisperLanguage;
    followSpeaker?: boolean; trackingMode?: TrackingMode; activeColor?: string;
    lastCaptionChoice?: string;
  };

  let {
    sourceId, watchUrl, proxyUrl, mediaReady, mediaDuration, hasAudio, transcript,
    localMode = false, sourcePending = false, prepareReference, onGenerated
  }: {
    sourceId?: string;
    watchUrl?: string;
    proxyUrl?: string;
    mediaReady: boolean;
    mediaDuration: number;
    hasAudio: boolean;
    transcript?: Transcript;
    localMode?: boolean;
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
  let limit = $state(defaultMaxClips);
  let searchMode = $state<'heatmap' | 'manual'>('heatmap');
  let captionChoice = $state<string>();
  let lastCaptionChoice = $state<string>();
  let fontId = $state('builtin-nunito-black');
  let color = $state('#FFFFFF');
  let activeColor = $state('#F9DE68');
  let stroke = $state('#101116');
  let strokeWidth = $state<number | undefined>(5);
  let size = $state(56);
  let captionEffect = $state<Effect>(singleWordPop.effect);
  let singleWordIndex = $state(0);
  let subtitlePosition = $state<Position>('bottom');
  let subtitleOpacity = $state(0);
  let title = $state<Title>({ text: '', ...defaultTitlePlacement, background_style: 'full', size: 30 });
  let first = $state('');
  let last = $state('');
  let heatmapStatus = $state<Heatmap['status']>();
  let transcripts = $state<Transcript[]>([]);
  let fonts = $state<Schema['LibraryView'][]>([]);
  let asrAvailable = $state(false);
  let asrModels = $state<string[]>(['tiny', 'base', 'small', 'medium', 'large-v3']);
  let whisperModel = $state('medium');
  let whisperLanguage = $state<WhisperLanguage>('');
  let localAsrModel = $state<string | null>(null);
  let busy = $state('');
  let error = $state('');
  let message = $state('');
  let pending = $state<Draft['pending']>();
  let transcriptionJob = $state<Job>();
  let stopGeneration = false;
  let previewKey = $state<string>();
  const previewItem = $derived(moments.find((item) => key(item) === previewKey));
  let restored = $state(false);
  let active = true;
  const key = (item: Range) => `${item.start_ms}-${item.end_ms}`;
  const hasLocalMediaLayout = $derived(mediaReady || localMode);
  const youtubeClipMode = $derived(!hasLocalMediaLayout);
  const automaticCaptions = $derived(asrAvailable && (youtubeClipMode || hasAudio));
  const captionMode = $derived(captionChoice ?? (automaticCaptions ? 'auto' : 'off'));
  const scanFormId = $derived(!localMode && searchMode === 'heatmap' ? 'clipper-scan' : undefined);
  const thumbnail = $derived(watchUrl ? `https://i.ytimg.com/vi/${encodeURIComponent(new URL(watchUrl).searchParams.get('v') ?? '')}/mqdefault.jpg` : undefined);
  const selected = $derived(moments.filter((item) => picked.includes(key(item))));
  const outside = $derived(mediaReady && selected.some((item) => item.end_ms > mediaDuration));
  const split = $derived(layout === 'split-left' || layout === 'split-right');
  const tracking = $derived(autoFraming && !split);
  const captionY = $derived(captionEffect === 'animotion' && subtitlePosition === 'bottom'
    ? animotion.y : subtitleY[subtitlePosition]);
  const titleSize = $derived(title.size ?? (title.background_style === 'compact' ? 36 : 48));
  const titleText = $derived.by(() => {
    const text = title.text.trim();
    if (!text) return '';
    const base = text.replace(/(?:\s*😭\uFE0F?)+$/u, '');
    return `${base}😭😭`;
  });
  const versions = $derived(transcript && !transcripts.some((item) => item.id === transcript.id)
    ? [transcript, ...transcripts] : transcripts);
  const nextCaptionChoice = $derived(
    lastCaptionChoice && (lastCaptionChoice === 'auto' ? automaticCaptions : versions.some((item) => item.id === lastCaptionChoice))
      ? lastCaptionChoice : automaticCaptions ? 'auto' : versions[0]?.id
  );
  const canGenerate = $derived(
    !busy && !!sourceId && selected.length > 0 && (
      youtubeClipMode
        ? !(captionMode === 'auto' && !asrAvailable)
        : (mediaReady && !outside && !(captionMode === 'auto' && (!asrAvailable || !hasAudio)))
    )
  );

  onMount(() => {
    try {
      const saved = sourceId && sessionStorage.getItem(`clippo-generator-${sourceId}`);
      if (saved) {
        const draft = JSON.parse(saved) as Draft;
        ({ moments, picked, seconds, captionMode: captionChoice, fontId, color, size, pending } = draft);
        lastCaptionChoice = draft.lastCaptionChoice;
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
        limit = draft.limit ?? defaultMaxClips;
        stroke = draft.stroke ?? '#101116';
        strokeWidth = draft.strokeWidth;
        whisperModel = draft.whisperModel ?? whisperModel;
        whisperLanguage = draft.whisperLanguage ?? whisperLanguage;
      }
    } catch {
      // Session storage may be unavailable in private contexts.
    }
    restored = true;
  });
  onDestroy(() => { active = false; });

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
      title, subtitlePosition, subtitleOpacity, aspect, padding, limit, stroke, strokeWidth, whisperModel, whisperLanguage,
      followSpeaker: autoFraming, trackingMode, activeColor, lastCaptionChoice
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

  function changeSubtitleSource(value: string) {
    const enabledChoice = value === 'off' ? captionMode : value;
    if (enabledChoice !== 'off') lastCaptionChoice = enabledChoice;
    captionChoice = value;
  }

  function chooseCaptionEffect(effect: Effect) {
    captionEffect = effect;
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
    });
  }

  function toggle(item: Range, checked: boolean) {
    const id = key(item);
    picked = checked ? [...picked, id] : picked.filter((value) => value !== id);
  }

  async function captionTranscript(id: string, mode: string) {
    if (mode !== 'auto') return mode;
    const chosenModel = whisperModel;
    const language = whisperLanguage || null;
    let job = await send<Job>('POST', `/sources/${id}/transcribe`, { model: chosenModel, language });
    try {
      while (active && ['queued', 'running', 'cancel_requested'].includes(job.state)) {
        transcriptionJob = job;
        message = job.state === 'cancel_requested'
          ? 'Cancelling automatic subtitles…'
          : `Preparing automatic subtitles (${chosenModel}, ${language === 'id' ? 'Indonesian' : 'auto-detect language'})…`;
        await new Promise((resolve) => setTimeout(resolve, 1500));
        if (!active) return null;
        job = await request<Job>(`/jobs/${job.id}`);
      }
      if (stopGeneration || job.state === 'cancelled') return null;
      if (job.state !== 'succeeded') throw new Error(job.error ?? 'Automatic subtitles did not finish.');
      if (!job.transcript_id) throw new Error('Restart Clippo to use the updated subtitle transcriber.');
      transcripts = (await api.transcripts(id)).items;
      return job.transcript_id;
    } finally {
      transcriptionJob = undefined;
    }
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
    stopGeneration = false;
    void perform('generate', async () => {
      const clips = selected.map(({ name, start_ms, end_ms }, index) => ({
        name: `${name} ${index + 1}`, start_ms, end_ms
      }));
      const baseTitle = titleText ? { ...title, text: titleText } : null;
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
              ? { ...captionBase, whisper_model: whisperModel, language: whisperLanguage || null }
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
      if (stopGeneration || transcriptId === null) {
        message = 'Generation cancelled.';
        return;
      }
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
      <span class="compact-title-words">{titleText}</span>
    </span>
  {:else}
    <span class="full-title-text" style:font-size={fontSize}
      style:background-color={`rgb(0 0 0 / ${title.background_opacity}%)`}>{titleText}</span>
  {/if}
{/snippet}

{#snippet ratioField()}
  <div class="field">
    <label for="generator-aspect">Ratio</label>
    <select id="generator-aspect" name="aspect" bind:value={aspect} disabled={!!busy}>
      <option value="9:16">9:16 (Shorts)</option><option value="16:9">16:9</option>
      <option value="1:1">1:1</option><option value="4:5">4:5</option>
    </select>
  </div>
{/snippet}

{#snippet positionField<T extends TitlePosition>(label: string, name: string, options: { value: T; label: string }[], position: T, onSelect: (value: T) => void, disabled = false)}
  <fieldset class="position-field" disabled={disabled || !!busy}>
    <legend>{label}</legend>
    <div class="position-options">
      {#each options as option (option.value)}
        <label>
          <input class="sr-only" type="radio" {name} value={option.value} checked={position === option.value}
            onchange={() => onSelect(option.value)} />
          <span>{option.label}</span>
        </label>
      {/each}
    </div>
  </fieldset>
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
          <div class="scan-picker">
            <select id="scan-mode" name="mode" bind:value={searchMode} disabled={!!busy}>
              <option value="heatmap">Most Replayed</option>
              <option value="manual">Custom start/end</option>
            </select>
            {#if searchMode === 'heatmap'}
              <button type="submit" form="clipper-scan" class="button" disabled={!!busy}>
                {busy === 'find' ? 'Scanning…' : 'Scan heatmap'}
              </button>
            {/if}
          </div>
        </div>
        {@render ratioField()}
      </div>

      {#if searchMode === 'manual'}
        {@render manualFields()}
      {:else}
        <div class="scan-options">
          <label class="field"><span>Clip length (s)</span>
            <input form={scanFormId} type="number" min="15" max="180" required bind:value={seconds} disabled={!!busy} />
          </label>
          <details class="disclosure">
            <summary>Add timestamp</summary>
            {@render manualFields()}
          </details>
        </div>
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

    <section class="styling-panel stack" aria-label="Title & subtitles">
      <div class="form-row row-2 quick-style">
        <div class="style-group">
          <label class="field"><span>Title text</span>
            <input type="text" maxlength="120" placeholder="Optional title" bind:value={title.text} disabled={!!busy} />
          </label>
          {@render positionField('Title position', 'title-position', titlePositions, title.position,
            (position) => { title.position = position; })}
          {#if titleText}
            <div class="title-demo" role="img" aria-label="Title style preview">
              {@render previewTitle(`${titleSize * .55}px`)}
            </div>
          {/if}
        </div>
        <div class="style-group">
          <button type="button" class="button speaker-toggle" role="switch" aria-label="Subtitles"
            aria-checked={captionMode !== 'off'} aria-describedby="generator-subtitle-status"
            disabled={!!busy || (captionMode === 'off' && !nextCaptionChoice)}
            onclick={() => {
              if (captionMode !== 'off') changeSubtitleSource('off');
              else if (nextCaptionChoice) changeSubtitleSource(nextCaptionChoice);
            }}>
            <span>Subtitles</span><span aria-hidden="true">{captionMode === 'off' ? 'Off' : 'On'}</span>
          </button>
          {@render positionField('Subtitle position', 'subtitle-position', positions, subtitlePosition,
            (position) => { subtitlePosition = position; }, captionMode === 'off')}
          <p id="generator-subtitle-status" class="field-help">
            {#if captionMode === 'off'}
              {nextCaptionChoice ? 'Subtitles are off.' : 'Automatic subtitles need Whisper and an audio track. You can also use an imported transcript.'}
            {:else}
              {captionMode === 'auto' ? `Whisper · ${whisperModel}` : versions.find((item) => item.id === captionMode)?.name ?? 'Imported transcript'}
              · {captionStyles[captionEffect]}
            {/if}
          </p>
        </div>
      </div>

      <details class="disclosure advanced-style">
        <summary>Advanced styling</summary>
        <div class="form-row row-2">
          <section class="style-group" aria-label="Title styling">
            <h3>Title</h3>
            <label class="field"><span>Title background</span>
              <select value={title.background_style ?? 'full'} disabled={!!busy}
                onchange={(event) => { title.background_style = event.currentTarget.value as Title['background_style']; }}>
                <option value="compact">Compact strip</option><option value="full">Full width</option>
              </select>
            </label>
            <label class="field"><span>Title background opacity ({title.background_opacity}%)</span>
              <input type="range" min="0" max="100" bind:value={title.background_opacity} disabled={!!busy} />
            </label>
            <label class="field"><span>Title font size ({titleSize}px)</span>
              <input type="range" min="12" max="96" value={titleSize} disabled={!!busy}
                oninput={(event) => { title.size = event.currentTarget.valueAsNumber; }} />
            </label>
            <div>
              <button class="button compact" type="button" disabled={!!busy}
                onclick={() => Object.assign(title, defaultTitlePlacement)}>Use lower strip</button>
            </div>
          </section>

          <section class="style-group" aria-label="Subtitle styling">
            <h3>Subtitles</h3>
            <div class="subtitle-fields">
              <div class="field">
                <label for="generator-subtitle">Subtitle source</label>
                <select id="generator-subtitle" name="subtitle" bind:value={() => captionMode, changeSubtitleSource} disabled={!!busy}>
                  <option value="off">Off</option>
                  <option value="auto" disabled={!automaticCaptions}>Automatic · local Whisper</option>
                  {#each versions as version (version.id)}<option value={version.id}>{version.name}</option>{/each}
                </select>
              </div>
              <div class="field">
                <label for="generator-whisper-model">Model (Whisper)</label>
                <select id="generator-whisper-model" name="whisper_model" bind:value={whisperModel}
                  disabled={!!busy || !asrAvailable || captionMode !== 'auto'}>
                  {#each asrModels as model (model)}
                    <option value={model}>{localAsrModel && model === localAsrModel ? `${model} (local)` : model}</option>
                  {/each}
                </select>
              </div>
              <div class="field">
                <label for="generator-whisper-language">Whisper language</label>
                <select id="generator-whisper-language" bind:value={whisperLanguage}
                  disabled={!!busy || captionMode !== 'auto'}>
                  <option value="">Auto-detect</option>
                  <option value="id">Bahasa Indonesia</option>
                </select>
              </div>
              <div class="field">
                <label for="generator-font">Font Subtitle</label>
                <select id="generator-font" name="font_id" bind:value={fontId} disabled={!!busy}>
                  <option value="">Default</option>
                  {#each fonts as font (font.id)}<option value={font.id}>{font.name}</option>{/each}
                </select>
              </div>
              <label class="field"><span id="generator-captionEffect-label">Caption style</span>
                <select aria-labelledby="generator-captionEffect-label" value={captionEffect} disabled={!!busy}
                  onchange={(event) => chooseCaptionEffect(event.currentTarget.value as Effect)}>
                  {#each Object.entries(captionStyles) as [value, label] (value)}
                    <option {value}>{label}</option>
                  {/each}
                </select>
              </label>
              <label class="field"><span>Subtitle background opacity ({subtitleOpacity}%)</span>
                <input type="range" min="0" max="100" bind:value={subtitleOpacity} disabled={!!busy} />
              </label>
              <label class="field"><span>Font size</span><input type="range" min="16" max="144" bind:value={size} disabled={!!busy} /></label>
              <label class="field"><span>Stroke width (px)</span>
                <input type="number" min="0" max="12" bind:value={strokeWidth} placeholder="Auto" disabled={!!busy} />
              </label>
              <div class="caption-colors full-width">
                <label class="field"><span>Text color</span><input type="color" bind:value={color} disabled={!!busy} /></label>
                <label class="field"><span>Active word color</span><input type="color" bind:value={activeColor} disabled={!!busy} /></label>
                <label class="field"><span>Stroke color</span><input type="color" bind:value={stroke} disabled={!!busy} /></label>
              </div>
              <div class="caption-demo full-width" role="img" aria-label="Subtitle style preview"
                style:background-color={`rgb(0 0 0 / ${subtitleOpacity}%)`}>
                {@render captionSample(.55)}
              </div>
            </div>
          </section>
        </div>
      </details>
    </section>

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

    {#if heatmapStatus === 'no_markers'}
      <p class="muted">No Most Replayed moments were available. Add a custom timestamp instead.</p>
    {:else if heatmapStatus === 'unavailable'}
      <p class="muted">YouTube timing data could not be reached. Try again or add a custom timestamp.</p>
    {/if}

    {#if message}<p class="notice feedback" role="status">{message}</p>{/if}
    {#if error}<p class="notice error feedback" role="alert">{error}</p>{/if}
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
  <div class="action-bar" role="group" aria-label="Generation controls">
    <div class="actions">
      <button type="button" class="button primary" onclick={generate} disabled={!canGenerate}>
        {busy === 'generate' ? 'Preparing clips…' : 'Generate clips'}
      </button>
      {#if transcriptionJob}
        <CancelJobButton job={transcriptionJob} label="Cancel generation" onRequest={() => { stopGeneration = true; }} />
      {/if}
    </div>
    <p class="field-help action-help">
      {#if youtubeClipMode}
        {#if selected.length}
          {selected.length} {selected.length === 1 ? 'moment' : 'moments'} selected.
        {:else}
          No moments selected.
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
  .scan-picker { display: flex; gap: .5rem; }
  .scan-picker select { min-inline-size: 0; }
  .scan-picker .button { flex: none; }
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
    display: grid; place-items: center; inline-size: 100%; padding: .26em .4em;
    color: #eee; font-weight: 500; line-height: 1.05; text-align: center; overflow-wrap: anywhere;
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
  .styling-panel { display: flex; flex-direction: column; gap: .75rem; }
  .style-group { display: grid; gap: .75rem; }
  .style-group { min-inline-size: 0; }
  .quick-style { column-gap: 1.15rem; }
  .position-field { border: 0; margin: 0; padding: 0; min-inline-size: 0; }
  .position-field legend { margin-block-end: .35rem; padding: 0; font-size: .86rem; font-weight: 600; }
  .position-field:disabled { opacity: .5; }
  .position-options {
    display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: .15rem;
    padding: .18rem; background: var(--field); border: 1px solid var(--border); border-radius: .46rem;
  }
  .position-options label { position: relative; min-inline-size: 0; }
  .position-options span {
    display: grid; place-items: center; min-block-size: 1.75rem; border-radius: .28rem;
    color: var(--muted); font-size: .83rem; cursor: pointer;
  }
  .position-options input:checked + span { color: var(--accent); background: #343048; font-weight: 650; }
  .position-options input:focus-visible + span { outline: 1px solid var(--accent); }
  .position-field:disabled .position-options span { cursor: default; }
  .advanced-style { border-block-start: 1px solid var(--border); padding-block-start: .4rem; }
  .advanced-style > .form-row { margin-block-start: .7rem; gap: 1rem; }
  .advanced-style > .row-2 { grid-template-columns: minmax(0, 1fr) minmax(0, 1.5fr); }
  .caption-colors { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .4rem; }
  .scan-options { display: grid; grid-template-columns: 7rem minmax(0, 1fr); align-items: start; gap: .8rem; }
  .scan-options > .disclosure { padding-block-start: 1.45rem; }
  .scan-options > .disclosure[open] { padding-block-start: 0; }
  .disclosure { min-inline-size: 0; font-size: .85rem; }
  .disclosure summary { cursor: pointer; padding-block: .28rem; font-weight: 620; }
  .disclosure form, .subtitle-fields { margin-block-start: .55rem; }
  .subtitle-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem; }
  .subtitle-fields > .full-width { grid-column: 1 / -1; }
  .feedback { margin: 0; }
  .action-bar {
    position: sticky; inset-block-end: .5rem; z-index: 2;
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: .5rem 1rem;
    padding: .65rem .85rem; border: 1px solid var(--border); border-radius: .65rem; background: var(--panel);
  }
  .feedback.error { white-space: pre-line; }
  .action-help { font-size: .8rem; line-height: 1.35; }
  @media (max-width: 720px) {
    .row-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .row-3 > :last-child { grid-column: 1 / -1; }
  }
  @media (max-width: 520px) {
    .pane { padding: .85rem; }
    .row-2, .row-3, .subtitle-fields, .advanced-style > .row-2 { grid-template-columns: minmax(0, 1fr); }
    .scan-options > .disclosure[open] { grid-column: 1 / -1; }
    .row-3 > :last-child { grid-column: auto; }
    .segment-panel .moment { grid-template-columns: 4.5rem minmax(0, 1fr); }
    .segment-panel .moment-links { grid-column: 2; justify-content: start; }
    .segment-thumbnail { grid-row: span 2; }
    .moment-list { max-block-size: 10rem; }
  }
</style>

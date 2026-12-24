<script lang="ts">
  import { onMount } from 'svelte';
  import type { components } from './api/schema';
  import { api, request, send, errorMessage, type Transcript } from './api/client';
  import { timecode, youtubeTimestamp } from './format';
  type Result = components['schemas']['AnalysisResult'];
  type Run = components['schemas']['AnalysisView'];
  let { sourceId, onPreview, onAccepted, watchUrl, mediaReady, importedTranscript, onChoose }: {
    sourceId: string;
    onPreview: (start: number, end: number) => void;
    onAccepted: (id: string) => Promise<void>;
    watchUrl?: string;
    mediaReady: boolean;
    importedTranscript?: Transcript;
    onChoose?: (start: number, end: number) => void;
  } = $props();
  let savedTranscripts = $state<Transcript[]>([]);
  let transcript = $state('');
  const transcripts = $derived(importedTranscript && !savedTranscripts.some(({ id }) => id === importedTranscript.id)
    ? [importedTranscript, ...savedTranscripts] : savedTranscripts);
  $effect(() => {
    if (importedTranscript) transcript = importedTranscript.id;
  });
  let threshold = $state(60);
  let runs = $state<Run[]>([]);
  let result = $state<Result>();
  let busy = $state(false);
  let error = $state('');
  const labels: Record<string, string> = {
    source_too_short: 'The source is shorter than the requested clip length.',
    below_cutoff: 'No candidate met the score cutoff. Try a lower minimum score.',
    insufficient_transcript: 'The transcript has too little timed text for a recommendation.'
  };
  async function load(id: string) {
    result = await request<Result>(`/analyses/${id}/candidates`);
  }
  async function perform(task: () => Promise<void>) {
    if (busy) return;
    busy = true;
    error = '';
    try { await task(); } catch (cause) { error = errorMessage(cause); } finally { busy = false; }
  }
  async function refreshVersions() {
    savedTranscripts = (await api.transcripts(sourceId)).items;
    if (!transcripts.some((item) => item.id === transcript)) transcript = transcripts[0]?.id ?? '';
  }
  onMount(() => {
    void perform(async () => {
      await refreshVersions();
      runs = await request<Run[]>(`/sources/${sourceId}/analyses`);
      if (runs[0]) await load(runs[0].id);
    });
    const timer = setInterval(() => {
      if (result && ['queued', 'running', 'cancel_requested'].includes(result.job.state)) {
        const id = result.id;
        void perform(() => load(id));
      }
    }, 1200);
    return () => clearInterval(timer);
  });
  function analyze(event: SubmitEvent) {
    event.preventDefault();
    if (!transcript) return;
    void perform(async () => {
      const run = await send<Run>('POST', `/sources/${sourceId}/analyses`, { transcript_id: transcript, threshold });
      runs = [run, ...runs];
      await load(run.id);
    });
  }
  function review(id: string, action: 'accept' | 'reject' | 'reset') {
    const run = result?.id;
    if (!run) return;
    void perform(async () => {
      const candidate = await send<components['schemas']['CandidateView']>('PATCH', `/candidates/${id}`, { action });
      await load(run);
      if (action === 'accept' && candidate.clip_id) await onAccepted(candidate.clip_id);
    });
  }
</script>

<section class="panel stack exports-panel" aria-labelledby="suggestions">
  <div class="section-header">
    <h2 id="suggestions">Suggested clips</h2>
    <button class="button compact" disabled={busy} onclick={() => perform(refreshVersions)}>Refresh transcripts</button>
  </div>
  {#if transcripts.length}
    <form class="settings" onsubmit={analyze}>
      <label class="field"><span>Analysis transcript</span><select bind:value={transcript}>
        {#each transcripts as item (item.id)}<option value={item.id}>v{item.version} · {item.name}</option>{/each}
      </select></label>
      <label class="field"><span>Minimum score</span><input type="number" min="0" max="100" required bind:value={threshold} /></label>
      <button class="button primary" disabled={busy || !transcript}>Find clips</button>
    </form>
  {:else}
    <p class="muted">Import a transcript to find suggested clips.</p>
  {/if}
  {#if runs.length > 1}
    <label class="field"><span>Saved analysis</span>
      <select value={result?.id} disabled={busy} onchange={(event) => {
        const id = event.currentTarget.value;
        void perform(() => load(id));
      }}>
        {#each runs as run (run.id)}<option value={run.id}>{run.algorithm} · {run.id.slice(0, 8)}</option>{/each}
      </select>
    </label>
  {/if}
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  {#if result}
    <p class="muted" role="status">Transcript-only · {result.job.error ?? labels[result.outcome ?? ''] ?? result.job.stage}</p>
    {#if result.sampled}<p class="field-help">The worker sampled candidate windows across the source.</p>{/if}
    {#each result.candidates as item (item.id)}
      <article class="suggestion stack">
        <div class="section-header">
          {#if mediaReady}
            <button class="button compact" onclick={() => onPreview(item.start_ms, item.end_ms)}>
              Preview {timecode(item.start_ms)}–{timecode(item.end_ms)}
            </button>
          {:else}
            <strong class="mono">{timecode(item.start_ms)}–{timecode(item.end_ms)}</strong>
          {/if}
          <strong>{item.score.toFixed(1)} / 100</strong>
        </div>
        <p>{item.excerpt}</p>
        <p class="field-help">{item.reasons.map((reason) => reason.replaceAll('_', ' ')).join(' · ')} · {item.timing_quality} timing</p>
        <details>
          <summary>Score breakdown</summary>
          <ul>{#each Object.entries(item.features) as [key, value] (key)}
            <li class="field-help">{key.replaceAll('_', ' ')} · {value ? JSON.stringify(value) : 'Unavailable'}</li>
          {/each}</ul>
        </details>
        <div class="actions">
          {#if watchUrl}
            <a class="button" href={youtubeTimestamp(watchUrl, item.start_ms)} target="_blank" rel="noopener noreferrer">Open on YouTube</a>
          {/if}
          {#if onChoose}
            <button class="button" onclick={() => onChoose?.(item.start_ms, item.end_ms)}>{mediaReady ? 'Use in generator' : 'Add to moments'}</button>
          {/if}
          {#if item.clip_id}
            <a class="button" href="/editor/{item.clip_id}">Open editor</a>
          {:else if item.state === 'rejected'}
            <button class="button" disabled={busy} onclick={() => review(item.id, 'reset')}>Restore suggestion</button>
          {:else}
            <button class="button" disabled={busy} onclick={() => review(item.id, 'reject')}>Reject</button>
            {#if mediaReady}
              <button class="button primary" disabled={busy} onclick={() => review(item.id, 'accept')}>Accept as clip</button>
            {/if}
          {/if}
        </div>
      </article>
    {/each}
  {/if}
</section>

<style>
  .settings { display: flex; flex-wrap: wrap; align-items: end; gap: .6rem; }
  .suggestion { border-top: 1px solid var(--border); padding-top: .8rem; }
  details { font-size: .85rem; }
</style>

<script lang="ts">
  import { onMount } from 'svelte';
  import {
    api, errorMessage, request, send, type Job, type Transcript, type TranscriptFormat,
    type TranscriptSegment, type TranscriptWord
  } from './api/client';
  import { timecode, youtubeTimestamp } from './format';

  let { sourceId, onSeek, watchUrl, mediaReady, onImported }: {
    sourceId: string;
    onSeek: (ms: number) => void;
    watchUrl?: string;
    mediaReady: boolean;
    onImported: (transcript: Transcript) => void;
  } = $props();
  let file = $state<File>();
  let asrAvailable = $state(false);
  let asrJob = $state<Job>();
  let fileInput: HTMLInputElement;
  let language = $state('');
  let busy = $state('');
  let error = $state('');
  let versions = $state<Transcript[]>([]);
  let nextVersion = $state<number | null>(null);
  let selected = $state<Transcript>();
  let cues = $state<TranscriptSegment[]>([]);
  let nextCue = $state<number | null>(null);
  let expanded = $state<number>();
  let words = $state<TranscriptWord[]>([]);
  let nextWord = $state<number | null>(null);

  const timingLabels = {
    provided: 'Supplied timing',
    estimated: 'Estimated timing',
    mixed: 'Mixed timing'
  };

  function mergeVersions(items: Transcript[]) {
    const unique = new Map(versions.map((item) => [item.id, item]));
    for (const item of items) unique.set(item.id, item);
    versions = [...unique.values()].sort((a, b) => b.version - a.version);
  }

  async function run(label: string, action: () => Promise<void>) {
    if (busy) return;
    busy = label;
    error = '';
    try {
      await action();
    } catch (cause) {
      error = errorMessage(cause);
    } finally {
      busy = '';
    }
  }

  async function selectVersion(item: Transcript) {
    const result = await api.transcriptSegments(item.id);
    selected = item;
    cues = result.items;
    nextCue = result.next_offset;
    expanded = undefined;
    words = [];
    nextWord = null;
  }

  async function loadVersions(preferred?: Transcript) {
    const result = await api.transcripts(sourceId);
    versions = result.items;
    nextVersion = result.next_offset;
    if (preferred) mergeVersions([preferred]);
    const item = preferred ?? versions[0];
    if (item) await selectVersion(item);
  }

  onMount(() => {
    void run('versions', async () => {
      await loadVersions();
      asrAvailable = (await request<{available: boolean}>('/providers/asr')).available;
    });
    const timer = setInterval(() => {
      const current = asrJob;
      if (!busy && current && (current.state === 'queued' || current.state === 'running')) {
        void run('asr-status', async () => {
          asrJob = await request<Job>(`/jobs/${current.id}`);
          if (asrJob.state === 'succeeded') {
            await loadVersions();
            if (selected) onImported(selected);
          }
        });
      }
    }, 1500);
    return () => clearInterval(timer);
  });

  function transcribe() {
    void run('asr', async () => {
      asrJob = await send<Job>('POST', `/sources/${sourceId}/transcribe`, {});
      if (asrJob.state === 'succeeded') {
        await loadVersions();
        if (selected) onImported(selected);
      }
    });
  }

  function submit(event: SubmitEvent) {
    event.preventDefault();
    const chosen = file;
    if (!chosen || busy) return;
    const extension = chosen.name.split('.').at(-1)?.toLowerCase();
    if (extension !== 'srt' && extension !== 'vtt' && extension !== 'json') {
      error = 'Choose an SRT, WebVTT, or JSON transcript.';
      return;
    }
    const format: TranscriptFormat = extension;
    void run('import', async () => {
      const imported = await api.importTranscript(sourceId, chosen, format, language.trim());
      file = undefined;
      fileInput.value = '';
      await loadVersions(imported);
      onImported(imported);
    });
  }

  function moreVersions() {
    const offset = nextVersion;
    if (offset === null) return;
    void run('older', async () => {
      const result = await api.transcripts(sourceId, offset);
      mergeVersions(result.items);
      nextVersion = result.next_offset;
    });
  }

  function moreCues() {
    const id = selected?.id;
    const offset = nextCue;
    if (!id || offset === null) return;
    void run('cues', async () => {
      const result = await api.transcriptSegments(id, offset);
      cues = [...cues, ...result.items];
      nextCue = result.next_offset;
    });
  }

  function toggleWords(ordinal: number) {
    if (busy) return;
    if (expanded === ordinal) {
      expanded = undefined;
      return;
    }
    const id = selected?.id;
    if (!id) return;
    void run('words', async () => {
      const result = await api.transcriptWords(id, ordinal);
      words = result.items;
      nextWord = result.next_offset;
      expanded = ordinal;
    });
  }

  function moreWords() {
    const id = selected?.id;
    const offset = nextWord;
    const ordinal = expanded;
    if (!id || offset === null || ordinal === undefined) return;
    void run('more-words', async () => {
      const result = await api.transcriptWords(id, ordinal, offset);
      words = [...words, ...result.items];
      nextWord = result.next_offset;
    });
  }
</script>

<section class="panel stack transcripts" aria-labelledby="transcript-heading">
  <h2 id="transcript-heading">Transcript</h2>
  <form class="import-form" onsubmit={submit}>
    <label class="field">
      <span>Transcript file</span>
      <input
        type="file" accept=".srt,.vtt,.json" bind:this={fileInput} disabled={!!busy}
        onchange={(event) => { file = event.currentTarget.files?.[0]; }}
      />
    </label>
    <label class="field">
      <span>Language (optional)</span>
      <input type="text" bind:value={language} placeholder="e.g. id or en" maxlength="35" disabled={!!busy} />
    </label>
    <button class="button primary" disabled={!file || !!busy}>
      {busy === 'import' ? 'Importing…' : 'Import transcript'}
    </button>
  </form>
  {#if mediaReady && asrAvailable}
    <div class="section-header">
      <button class="button compact" onclick={transcribe} disabled={!!busy || asrJob?.state === 'running' || asrJob?.state === 'queued'}>Transcribe with local model</button>
      {#if asrJob}<span class="muted" role="status">{asrJob.error ?? asrJob.stage}</span>{/if}
    </div>
  {/if}
  {#if error}
    <p class="notice error" role="alert">
      {error}
      <button class="button compact" onclick={() => run('versions', () => loadVersions(selected))} disabled={!!busy}>Reload transcripts</button>
    </p>
  {/if}
  {#if busy === 'versions' && !selected}
    <p class="muted" role="status">Loading saved transcripts…</p>
  {:else if !selected && !error}
    <p class="muted">Choose an SRT, WebVTT, or Clippo JSON file up to 2 MiB.</p>
  {/if}

  {#if versions.length}
    <div class="version-row">
      <label class="field">
        <span>Transcript version</span>
        <select
          value={selected?.id ?? ''} disabled={!!busy}
          onchange={(event) => {
            const select = event.currentTarget;
            const item = versions.find(({ id }) => id === select.value);
            if (item) void run('select', () => selectVersion(item)).finally(() => {
              select.value = selected?.id ?? '';
            });
          }}
        >
          {#each versions as item (item.id)}
            <option value={item.id}>v{item.version} · {item.name}</option>
          {/each}
        </select>
      </label>
      {#if nextVersion !== null}
        <button class="button compact" disabled={!!busy} onclick={moreVersions}>Load older versions</button>
      {/if}
    </div>
  {/if}

  {#if selected}
    <div class="summary muted" aria-live="polite">
      <span class="quality">{timingLabels[selected.timing_quality]}</span>
      <span>{selected.segment_count} cues</span>
      <span>{selected.estimated_word_count} of {selected.word_count} words estimated</span>
      {#if selected.language}<span>{selected.language}</span>{/if}
    </div>
    {#if selected.has_overlaps}<p class="field-help">Some cues overlap. Their original times are preserved.</p>{/if}
    <ul class="cue-list">
      {#each cues as cue (cue.ordinal)}
        <li>
          <div class="cue-row">
            {#snippet cueContent()}
              <span class="mono cue-time">{timecode(cue.start_ms)}</span>
              <span class="cue-text">{cue.text}</span>
            {/snippet}
            {#if !mediaReady && watchUrl}
              <a class="cue-seek" href={youtubeTimestamp(watchUrl, cue.start_ms)} title="Open cue on YouTube" target="_blank" rel="noopener noreferrer">
                {@render cueContent()}
              </a>
            {:else}
              <button class="cue-seek" onclick={() => onSeek(cue.start_ms)} title="Seek to cue">
                {@render cueContent()}
              </button>
            {/if}
            <button
              class="button compact" aria-expanded={expanded === cue.ordinal} disabled={!!busy}
              onclick={() => toggleWords(cue.ordinal)}
            >{expanded === cue.ordinal ? 'Hide words' : 'Show words'}</button>
          </div>
          {#if expanded === cue.ordinal}
            <ul class="word-list">
              {#each words as word (word.ordinal)}
                <li>
                  <strong>{word.text}</strong>
                  <span class="mono">{timecode(word.start_ms)}–{timecode(word.end_ms)}</span>
                  <span>{word.quality === 'estimated' ? 'Estimated' : 'Supplied'}</span>
                </li>
              {/each}
            </ul>
            {#if nextWord !== null}<button class="button compact" disabled={!!busy} onclick={moreWords}>Load more words</button>{/if}
          {/if}
        </li>
      {/each}
    </ul>
    {#if nextCue !== null}
      <button class="button compact more-cues" disabled={!!busy} onclick={moreCues}>Load more cues</button>
    {/if}
  {/if}
</section>

<style>
  .transcripts { grid-column: 1 / -1; }
  .import-form, .version-row, .summary { display: flex; flex-wrap: wrap; gap: .65rem; align-items: end; }
  .import-form .field:first-child, .version-row .field { flex: 1 1 15rem; }
  .import-form .field:nth-child(2) { flex: 0 1 10rem; }
  .version-row .field { max-width: 33rem; }
  .summary { align-items: center; font-size: .82rem; }
  .quality { color: var(--accent); font-weight: 650; }
  .cue-list { list-style: none; margin: 0; }
  .cue-list > li { border-top: 1px solid var(--border); padding: .62rem 0; }
  .cue-row { display: flex; gap: .65rem; align-items: start; }
  .cue-row > .button { flex: none; }
  .cue-seek {
    flex: 1; display: flex; align-items: baseline; gap: .65rem; min-width: 0;
    text-align: left; padding: .3rem; border-radius: .35rem;
  }
  .cue-seek:hover { background: #303341; }
  .cue-time { color: var(--accent); font-size: .82rem; }
  .cue-text { white-space: pre-wrap; overflow-wrap: anywhere; font-size: .9rem; }
  .word-list { display: flex; flex-wrap: wrap; gap: .45rem; margin: .65rem 0; }
  .word-list li {
    display: grid; gap: .12rem; max-width: 100%; overflow-wrap: anywhere;
    padding: .4rem .55rem; border: 1px solid var(--border); border-radius: .4rem;
  }
  .word-list span { color: var(--muted); font-size: .73rem; }
  .more-cues { align-self: start; }
</style>

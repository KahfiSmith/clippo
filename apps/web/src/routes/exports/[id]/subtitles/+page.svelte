<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { onMount } from 'svelte';
  import { api, errorMessage, request, send } from '#lib/api/client.ts';
  import { timecode } from '#lib/format.ts';
  import type { components } from '#lib/api/schema.d.ts';

  type Schema = components['schemas'];
  type Word = Schema['JsonWord'];
  type Edit = Schema['WordEdit'];

  let subtitles = $state<Schema['YouTubeSubtitles']>();
  let item = $state<Schema['ExportView']>();
  let edits = $state<Record<string, Edit>>({});
  const maxOffset = 60_000;
  let offsetInput = $state<number | undefined>(0);
  let video = $state<HTMLVideoElement>();
  let selected = $state(0);
  let showTiming = $state(false);
  let busy = $state(false);
  let error = $state('');
  const offsetMs = $derived(offsetInput ?? 0);
  const changed = $derived(subtitles && (offsetMs !== (subtitles.offset_ms ?? 0) ||
    JSON.stringify(edits) !== JSON.stringify(subtitles.edits)));
  const currentWords = $derived(subtitles?.cues[selected]?.words.map((original, index) => {
    const key = `${selected}.${index}`;
    return { key, original, value: edits[key] ?? original, hidden: edits[key]?.hidden ?? false };
  }));

  onMount(() => {
    const path = `/exports/${page.params.id}`;
    void Promise.all([
      request<Schema['ExportView']>(path),
      request<Schema['YouTubeSubtitles']>(`${path}/subtitles`)
    ]).then(([exported, captions]) => {
      item = exported;
      subtitles = captions;
      edits = { ...captions.edits };
      offsetInput = captions.offset_ms ?? 0;
    }).catch((cause) => { error = errorMessage(cause); });
  });

  function selectCue(index: number) {
    selected = index;
    if (video && subtitles) video.currentTime = subtitles.cues[index].start_ms / 1000;
  }

  function updateWord(key: string, original: Word, patch: Partial<Edit>) {
    const next = { ...original, ...edits[key], ...patch };
    if (next.text === original.text && next.start_ms === original.start_ms && next.end_ms === original.end_ms && !next.hidden && !next.joined) {
      delete edits[key];
    } else {
      edits[key] = next;
    }
  }

  function updateWordText(key: string, original: Word, text: string) {
    const hidden = !text.trim();
    updateWord(key, original, hidden
      ? { ...original, hidden, joined: false }
      : { text, hidden, joined: false });
  }

  function adjustOffset(delta: number) {
    offsetInput = Math.max(-maxOffset, Math.min(maxOffset, offsetMs + delta));
  }

  async function renderCorrection(event: SubmitEvent) {
    event.preventDefault();
    if (!item || !subtitles || busy || !changed) return;
    const duration = subtitles.duration_ms;
    const invalid = Object.values(edits).some(({ text, start_ms, end_ms, joined }) =>
      !text.trim() || !Number.isInteger(start_ms) || !Number.isInteger(end_ms) || start_ms < 0 || end_ms > duration ||
      end_ms - start_ms < (joined ? 1 : text.trim().split(/\s+/).length));
    if (invalid) {
      error = 'Enter text and a positive timing range within the clip for each edited word.';
      return;
    }
    busy = true;
    error = '';
    try {
      await send<Schema['ExportView']>('POST', `/exports/${item.id}/subtitles`, {
        expected_revision: subtitles.revision, edits, offset_ms: offsetMs
      });
      await goto('/exports');
    } catch (cause) {
      error = errorMessage(cause);
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head><title>Edit subtitles · Clippo</title></svelte:head>

<div class="page-heading">
  <h1>Edit subtitles</h1>
  <a class="button compact" href="/exports">Back to Exports</a>
</div>
{#if error}<p class="notice error" role="alert">{error}</p>{/if}
{#if item?.asset_id && subtitles}
  <form class="subtitle-editor" onsubmit={renderCorrection}>
    <section class="panel stack clip-preview" aria-label="Original render">
      <strong>{item.name}</strong>
      <!-- The original render has burned-in captions. -->
      <!-- svelte-ignore a11y_media_has_caption -->
      <video bind:this={video} controls playsinline preload="metadata" src={api.asset(item.asset_id)}></video>
      <p class="muted">Corrections appear in the new MP4 after rendering.</p>
    </section>
    <section class="panel stack" aria-label="Subtitle corrections">
      <div class="section-header">
        <h2>Subtitle lines</h2>
        <button class="button primary" disabled={busy || !changed}>{busy ? 'Queuing…' : 'Render again'}</button>
      </div>
      <div class="subtitle-offset">
        <label class="field"><span>Subtitle offset (ms)</span>
          <input type="number" min={-maxOffset} max={maxOffset} step="1" bind:value={offsetInput}
            disabled={busy} aria-describedby="subtitle-offset-help" />
        </label>
        <button type="button" class="button compact" disabled={busy || offsetMs <= -maxOffset}
          onclick={() => adjustOffset(-100)}>100 ms earlier</button>
        <button type="button" class="button compact" disabled={busy || offsetMs >= maxOffset}
          onclick={() => adjustOffset(100)}>100 ms later</button>
        <p id="subtitle-offset-help" class="field-help">Negative shows all subtitles earlier. Positive shows them later.</p>
      </div>
      <ul class="cue-list" aria-label="Subtitle lines">
        {#each subtitles.cues as cue, index}
          <li>
            <button type="button" class="button cue" aria-pressed={selected === index} disabled={busy}
              onclick={() => selectCue(index)}>
              <span class="mono muted">{timecode(cue.start_ms)}</span>
              <span>{cue.words.map((word, wordIndex) => {
                const edit = edits[`${index}.${wordIndex}`];
                return edit?.hidden ? '' : edit?.text ?? word.text;
              }).filter(Boolean).join(' ') || 'All words hidden'}</span>
            </button>
          </li>
        {/each}
      </ul>
      {#if currentWords}
        <label class="timing-toggle"><input type="checkbox" bind:checked={showTiming} disabled={busy} /> Edit word timing</label>
        {#key selected}
          <div class="stack words">
            {#each currentWords as { key, original, value, hidden }, index (key)}
              <div class="word-row">
                <label class="field"><span>Word {index + 1}</span>
                  <input type="text" maxlength="160" disabled={busy} value={hidden ? '' : value.text}
                    placeholder={hidden ? 'Hidden in export' : undefined}
                    oninput={(event) => updateWordText(key, original, event.currentTarget.value)} />
                </label>
                {#if showTiming && !hidden}
                  <label class="field"><span>Start (ms)</span>
                    <input type="number" min="0" max={subtitles.duration_ms} required disabled={busy} value={value.start_ms}
                      oninput={(event) => updateWord(key, original, { start_ms: event.currentTarget.valueAsNumber })} />
                  </label>
                  <label class="field"><span>End (ms)</span>
                    <input type="number" min="1" max={subtitles.duration_ms} required disabled={busy} value={value.end_ms}
                      oninput={(event) => updateWord(key, original, { end_ms: event.currentTarget.valueAsNumber })} />
                  </label>
                {/if}
              </div>
            {/each}
          </div>
        {/key}
      {/if}
    </section>
  </form>
{:else if !error}
  <p class="muted" role="status">Loading subtitles…</p>
{/if}

<style>
  .subtitle-editor { display: grid; grid-template-columns: minmax(14rem, 1fr) minmax(0, 2fr); gap: 1rem; align-items: start; }
  .clip-preview video { width: 100%; max-height: 65vh; }
  .subtitle-offset { display: flex; flex-wrap: wrap; align-items: end; gap: .45rem; }
  .subtitle-offset .field { flex: 0 1 10rem; }
  .subtitle-offset p { flex: 1 0 100%; }
  .cue-list { display: grid; gap: .35rem; list-style: none; overflow: auto; max-height: 16rem; margin: 0; padding: 0 .3rem 0 0; }
  .cue { width: 100%; justify-content: flex-start; align-items: start; text-align: left; }
  .cue[aria-pressed="true"] { border-color: var(--accent); }
  .timing-toggle { display: flex; align-items: center; gap: .5rem; }
  .words { gap: .55rem; }
  .word-row { display: flex; flex-wrap: wrap; gap: .55rem; }
  .word-row .field { flex: 1 1 8rem; }
  @media (max-width: 760px) { .subtitle-editor { grid-template-columns: 1fr; } }
</style>

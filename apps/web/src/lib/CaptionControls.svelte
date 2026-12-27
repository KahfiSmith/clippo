<script lang="ts">
  import { onMount } from 'svelte';
  import { api, errorMessage, request, type Transcript, type TranscriptSegment, type TranscriptWord } from './api/client';
  import { timecode } from './format';
  import { animotion, singleWordPop } from './captionPresets';
  import type { components } from './api/schema';
  type Style = NonNullable<components['schemas']['Document']['captions']>;
  type Library = components['schemas']['LibraryView'];
  let { sourceId, style, onChange }: { sourceId: string; style?: Style | null; onChange: (value: Style | null) => void } = $props();
  let transcripts = $state<Transcript[]>([]);
  let fonts = $state<Library[]>([]);
  let cues = $state<TranscriptSegment[]>([]);
  let words = $state<TranscriptWord[]>([]);
  let selectedCue = $state(0);
  let cueOffset = $state(0);
  let nextCue = $state<number | null>(null);
  let selectedWord = $state(0);
  let previous = $state('');
  let error = $state('');
  let busy = $state(false);
  const effects = ['static', 'word-highlight', 'word-pop', 'single-word-pop', 'word-reveal', 'typewriter', 'highlight-box'] as const;
  const word = $derived(words.find((item) => item.ordinal === selectedWord));
  const key = $derived(`${selectedCue}.${selectedWord}`);
  const edit = $derived(style?.overrides?.[key] ?? (word ? {
    text: word.text, start_ms: word.start_ms, end_ms: word.end_ms, hidden: false, joined: false
  } : undefined));

  function patch(values: Partial<Style>) {
    if (style) onChange({ ...style, ...values });
  }
  function selectTranscript(id: string) {
    if (!id) { onChange(null); return; }
    onChange({
      transcript_id: id, font_id: null, effect: 'word-highlight', fill: '#FFFFFF',
      active: '#F9DE68', stroke: '#101116', size: 56, y: .78,
      max_words: 5, offset_ms: 0, background_opacity: 0, overrides: {}
    });
  }
  async function refresh() {
    try {
      [transcripts, fonts] = await Promise.all([
        api.transcripts(sourceId).then((entry) => entry.items),
        request<Library[]>('/library/fonts')
      ]);
    } catch (cause) { error = errorMessage(cause); }
  }
  onMount(() => { void refresh(); });
  async function showWords(id: string, ordinal: number) {
    try {
      const data = await api.transcriptWords(id, ordinal);
      if (style?.transcript_id !== id) return;
      selectedCue = ordinal;
      words = data.items;
      selectedWord = words[0]?.ordinal ?? 0;
    } catch (cause) { error = errorMessage(cause); }
  }
  async function loadCues(id: string, offset = 0) {
    try {
      const data = await api.transcriptSegments(id, offset);
      if (style?.transcript_id !== id) return;
      cues = data.items;
      cueOffset = offset;
      nextCue = data.next_offset;
      if (cues[0]) await showWords(id, cues[0].ordinal);
    } catch (cause) { error = errorMessage(cause); }
  }
  $effect(() => {
    const id = style?.transcript_id ?? '';
    if (id === previous) return;
    previous = id;
    cues = [];
    words = [];
    if (id) void loadCues(id);
  });
  async function uploadFont(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    busy = true;
    error = '';
    try {
      const font = await api.uploadFont(file);
      fonts = [...fonts, font];
      patch({ font_id: font.id });
    } catch (cause) { error = errorMessage(cause); } finally { busy = false; input.value = ''; }
  }
  function editWord(value: Partial<NonNullable<typeof edit>>) {
    if (!style || !edit) return;
    patch({ overrides: { ...style.overrides, [key]: { ...edit, ...value } } });
  }
  function merge() {
    const following = words.find((item) => item.ordinal === selectedWord + 1);
    if (!style || !edit || !following) return;
    const nextKey = `${selectedCue}.${following.ordinal}`;
    const next = style.overrides?.[nextKey] ?? following;
    patch({ overrides: {
      ...style.overrides, [key]: { ...edit, text: `${edit.text} ${next.text}`, end_ms: next.end_ms, joined: true },
      [nextKey]: { text: next.text, start_ms: next.start_ms, end_ms: next.end_ms, hidden: true, joined: false }
    } });
  }
</script>

<section class="stack" aria-label="Captions">
  <div class="section-header"><h2>Captions</h2><button class="button compact" onclick={refresh}>Refresh sources</button></div>
  <label class="field"><span>Caption transcript</span>
    <select value={style?.transcript_id ?? ''} onchange={(event) => selectTranscript(event.currentTarget.value)}>
      <option value="">No captions</option>
      {#each transcripts as item (item.id)}<option value={item.id}>v{item.version} · {item.name}</option>{/each}
    </select>
  </label>
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  {#if style}
    <div class="time-fields">
      <label class="field"><span>Caption effect</span><select value={style.effect}
        onchange={(event) => {
          const effect = event.currentTarget.value as Style['effect'];
          if (effect === 'animotion') patch(animotion);
          else if (effect === singleWordPop.effect) patch(singleWordPop);
          else patch({ effect });
        }}>
        <option value="animotion">Animotion</option>
        {#each effects as effect (effect)}<option value={effect}>{effect === singleWordPop.effect ? 'Single Word Pop' : effect.replaceAll('-', ' ')}</option>{/each}
      </select></label>
      <label class="field"><span>Font</span><select value={style.font_id ?? ''}
        onchange={(event) => patch({font_id:event.currentTarget.value || null})}>
        <option value="">Built-in sans</option>
        {#each fonts as font (font.id)}<option value={font.id}>{font.name}</option>{/each}
      </select></label>
    </div>
    <label class="field"><span>Upload font</span><input type="file" accept=".ttf,.otf" disabled={busy} onchange={uploadFont} /></label>
    <div class="time-fields">
      <label class="field"><span>Font size</span><input type="number" min="16" max="144" value={style.size} onchange={(event) => patch({size:event.currentTarget.valueAsNumber})} /></label>
      <label class="field"><span>Vertical position</span><input type="number" min=".12" max=".88" step=".01" value={style.y} onchange={(event) => patch({y:event.currentTarget.valueAsNumber})} /></label>
      <label class="field"><span>Subtitle background opacity ({style.background_opacity ?? 0}%)</span>
        <input type="range" min="0" max="100" value={style.background_opacity ?? 0}
          onchange={(event) => patch({background_opacity:event.currentTarget.valueAsNumber})} />
      </label>
      <label class="field"><span>Caption color</span><input type="color" value={style.fill} onchange={(event) => patch({fill:event.currentTarget.value})} /></label>
      <label class="field"><span>Active word color</span><input type="color" value={style.active} onchange={(event) => patch({active:event.currentTarget.value})} /></label>
      <label class="field"><span>Offset (ms)</span><input type="number" min="-60000" max="60000" value={style.offset_ms} onchange={(event) => patch({offset_ms:event.currentTarget.valueAsNumber})} /></label>
      <label class="field"><span>Words per cue</span><input type="number" min="2" max="8" value={style.max_words} onchange={(event) => patch({max_words:event.currentTarget.valueAsNumber})} /></label>
    </div>
    {#if cues.length}
      <label class="field"><span>Edit cue</span><select value={selectedCue}
        onchange={(event) => style && showWords(style.transcript_id, Number(event.currentTarget.value))}>
        {#each cues as cue (cue.ordinal)}<option value={cue.ordinal}>{timecode(cue.start_ms)} · {cue.text.slice(0, 45)}</option>{/each}
      </select></label>
    {/if}
    {#if cueOffset || nextCue !== null}
      <div class="actions">
        <button class="button compact" disabled={!cueOffset} onclick={() => style && loadCues(style.transcript_id, Math.max(0, cueOffset - 50))}>Earlier cues</button>
        <button class="button compact" disabled={nextCue === null} onclick={() => style && nextCue !== null && loadCues(style.transcript_id, nextCue)}>Later cues</button>
      </div>
    {/if}
    {#if words.length}
      <label class="field"><span>Edit word</span><select bind:value={selectedWord}>
        {#each words as token (token.ordinal)}<option value={token.ordinal}>{token.text} · {token.quality}</option>{/each}
      </select></label>
    {/if}
    {#if edit && word}
      <label class="field"><span>Word text</span><input value={edit.text} maxlength="160"
        onchange={(event) => editWord({text:event.currentTarget.value,joined:false})} /></label>
      <p class="field-help">Insert a space to split the selected word.</p>
      <div class="time-fields">
        <label class="field"><span>Word start (ms)</span><input type="number" min="0" value={edit.start_ms} onchange={(event) => editWord({start_ms:event.currentTarget.valueAsNumber})} /></label>
        <label class="field"><span>Word end (ms)</span><input type="number" min="1" value={edit.end_ms} onchange={(event) => editWord({end_ms:event.currentTarget.valueAsNumber})} /></label>
      </div>
      <div class="actions">
        <button class="button compact" onclick={merge} disabled={selectedWord >= words.length - 1}>Merge with next</button>
        <button class="button compact" onclick={() => editWord({hidden:!edit?.hidden})}>{edit.hidden ? 'Restore word' : 'Hide word'}</button>
      </div>
    {/if}
  {/if}
</section>

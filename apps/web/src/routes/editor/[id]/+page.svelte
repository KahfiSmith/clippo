<script lang="ts">
  import { onMount } from 'svelte';
  import { page } from '$app/state';
  import { beforeNavigate, goto } from '$app/navigation';
  import { api, errorMessage, request, send } from '#lib/api/client.ts';
  import { timecode } from '#lib/format.ts';
  import CaptionControls from '#lib/CaptionControls.svelte';
  import type { components } from '#lib/api/schema.d.ts';

  type Editor = components['schemas']['EditorView'];
  type Document = Editor['document'];
  type Layer = Document['layers'][number];
  type Library = components['schemas']['LibraryView'];
  type Geometry = Pick<Layer, 'x' | 'y' | 'w' | 'h'>;
  type LayerDrag = { id: string; mode: 'move' | 'resize'; pointer: number; originX: number;
    originY: number; bounds: DOMRect; original: Geometry; value: Geometry };
  type TrimDrag = { key: 'start_ms' | 'end_ms'; pointer: number; value: number };
  type Draft = { name: string; start_ms: number; end_ms: number; document: Document };
  let item = $state<Editor>();
  let draft = $state<Draft>();
  let signature = $state('');
  let selected = $state('');
  let undo = $state<Draft[]>([]);
  let redo = $state<Draft[]>([]);
  let error = $state('');
  let saving = $state(false);
  let exporting = $state(false);
  let exportMessage = $state('');
  let templateName = $state('');
  let position = $state(0);
  let playing = $state(false);
  let video: HTMLVideoElement | undefined = $state();
  let screen: HTMLDivElement | undefined = $state();
  let trimTrack: HTMLDivElement | undefined = $state();
  let layerDrag = $state<LayerDrag>();
  let trimDrag = $state<TrimDrag>();
  const stills = [0, 1, 2, 3, 4, 5, 6, 7];
  let timer: ReturnType<typeof setTimeout>;
  let pending: Promise<boolean> | undefined;
  let destroyed = false;
  let animation = 0;
  const coordinates = ['x','y','w','h'] as const;
  const primary = $derived(draft?.document.layers.find((layer) => layer.kind === 'video')?.id);
  const active = $derived(draft?.document.layers.find((layer) => layer.id === selected));
  const activeBox = $derived(active ? geometry(active) : undefined);
  const trimStart = $derived((trimDrag?.key === 'start_ms' ? trimDrag.value : draft?.start_ms ?? 0)
    / (item?.source_duration_ms || 1) * 100);
  const trimEnd = $derived((trimDrag?.key === 'end_ms' ? trimDrag.value : draft?.end_ms ?? 0)
    / (item?.source_duration_ms || 1) * 100);
  const clipTime = $derived(Math.max(0, position - (draft?.start_ms ?? 0)));
  const frame = $derived(Math.floor(clipTime * 30 / 1000));
  const dirty = $derived(!!draft && JSON.stringify(draft) !== signature);

  function plain(value: Draft): Draft { return JSON.parse(JSON.stringify(value)); }
  function unpack(value: Editor): Draft {
    return { name: value.name, start_ms: value.start_ms, end_ms: value.end_ms, document: value.document };
  }
  async function load() {
    try {
      const value = await request<Editor>(`/clips/${page.params.id}/document`);
      item = value;
      draft = unpack(value);
      signature = JSON.stringify(draft);
      selected = value.document.layers[0].id;
      position = value.start_ms;
      undo = [];
      redo = [];
      error = '';
    } catch (cause) { error = errorMessage(cause); }
  }
  onMount(() => {
    void load();
    return () => { destroyed = true; clearTimeout(timer); cancelAnimationFrame(animation); };
  });
  function change(action: (data: Draft) => void) {
    if (!draft) return;
    const next = plain(draft);
    action(next);
    if (JSON.stringify(next) === JSON.stringify(draft)) return;
    undo = [...undo.slice(-39), plain(draft)];
    redo = [];
    draft = next;
  }
  function travel(back: boolean) {
    if (!draft) return;
    const stack = back ? undo : redo;
    const previous = stack.at(-1);
    if (!previous) return;
    if (back) { undo = stack.slice(0, -1); redo = [...redo, plain(draft)]; }
    else { redo = stack.slice(0, -1); undo = [...undo, plain(draft)]; }
    draft = previous;
  }
  function patchLayer(values: Partial<Layer>) {
    change((next) => {
      const layer = next.document.layers.find((item) => item.id === selected);
      if (!layer) return;
      Object.assign(layer, values);
      layer.x = Math.min(layer.x ?? 0, 1 - (layer.w ?? 1));
      layer.y = Math.min(layer.y ?? 0, 1 - (layer.h ?? 1));
    });
  }
  function moveLayer(direction: number) {
    change((next) => {
      const index = next.document.layers.findIndex((item) => item.id === selected);
      const target = index + direction;
      if (index < 0 || target < 0 || target >= next.document.layers.length) return;
      [next.document.layers[index], next.document.layers[target]] =
        [next.document.layers[target], next.document.layers[index]];
    });
  }
  function addLayer(kind: Layer['kind'], asset?: string) {
    const id = crypto.randomUUID();
    change((next) => {
      if (kind === 'video' && next.document.layers.filter((layer) => layer.kind === 'video').length === 1) {
        const first = next.document.layers.find((layer) => layer.kind === 'video');
        if (first) Object.assign(first, { x: 0, y: 0, w: 1, h: .5 });
      }
      const layer: Layer = { id, kind, x: .1, y: .65, w: .8, h: .2, fit: 'contain',
        zoom: 1, anchor_x: .5, anchor_y: .5, text: '', color: '#FFFFFF', size: 42, start_ms: 0, background_opacity: 0 };
      if (kind === 'video') Object.assign(layer, { x: 0, y: .5, w: 1, h: .5, fit: 'cover' });
      if (kind === 'text') layer.text = 'Your text';
      if (asset) layer.asset_id = asset;
      next.document.layers.push(layer);
    });
    selected = id;
  }
  function removeLayer() {
    if (active?.kind === 'video' && draft?.document.layers.filter((layer) => layer.kind === 'video').length === 1) return;
    change((next) => { next.document.layers = next.document.layers.filter((layer) => layer.id !== selected); });
    selected = draft?.document.layers[0].id ?? '';
  }
  async function importImage(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    try {
      const asset = await request<Library>(`/library/images?filename=${encodeURIComponent(file.name)}`, {
        method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file
      });
      addLayer('image', asset.id);
    } catch (cause) { error = errorMessage(cause); } finally { input.value = ''; }
  }
  function save(force = false): Promise<boolean> {
    if (pending) return pending;
    if (!item || !draft || (!force && !dirty)) return Promise.resolve(true);
    const current = plain(draft);
    const revision = item.revision;
    const id = item.id;
    saving = true;
    error = '';
    pending = send<Editor>('PUT', `/clips/${id}/document`, { ...current, expected_revision: revision })
      .then((updated) => {
        item = updated;
        signature = JSON.stringify(current);
        return true;
      })
      .catch((cause) => { error = errorMessage(cause); return false; })
      .finally(() => { pending = undefined; saving = false; });
    return pending;
  }
  $effect(() => {
    if (!dirty || saving || error) return;
    clearTimeout(timer);
    timer = setTimeout(() => { if (!destroyed) void save(); }, 500);
    return () => clearTimeout(timer);
  });
  beforeNavigate((navigation) => {
    if (!dirty) return;
    if (navigation.willUnload) { navigation.cancel(); return; }
    if (!navigation.to?.url) return;
    const target = navigation.to.url;
    navigation.cancel();
    void (async () => {
      while (dirty) { if (!await save()) return; }
      await goto(target);
    })();
  });
  async function saveTemplate(event: SubmitEvent) {
    event.preventDefault();
    if (!item) return;
    try {
      while (dirty) { if (!await save()) return; }
      await send('POST', '/templates/from-clip', {clip_id:item.id,name:templateName.trim()});
      templateName = '';
      exportMessage = 'Template saved.';
    } catch (cause) { error = errorMessage(cause); }
  }
  async function exportClip() {
    exporting = true;
    exportMessage = '';
    try {
      while (dirty) { if (!await save()) return; }
      if (item && !item.persisted && !await save(true)) return;
      if (item) {
        await api.exportClip(item);
        exportMessage = 'Export queued. Track it on the project page.';
      }
    } catch (cause) { error = errorMessage(cause); } finally { exporting = false; }
  }
  function seek(ms: number) {
    position = ms;
    for (const node of screen?.querySelectorAll('video') ?? []) {
      if (node.readyState >= 1) node.currentTime = ms / 1000;
    }
  }
  function timeUpdate() {
    if (!video || !draft || !playing) return;
    position = Math.round(video.currentTime * 1000);
    if (position >= draft.end_ms) { pause(); seek(draft.end_ms); return; }
    for (const node of (screen?.querySelectorAll('video') ?? [])) {
      if (node !== video && Math.abs(node.currentTime - video.currentTime) > .12) node.currentTime = video.currentTime;
    }
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(animation);
    for (const node of screen?.querySelectorAll('video') ?? []) node.pause();
  }
  function animate() {
    timeUpdate();
    if (playing) animation = requestAnimationFrame(animate);
  }
  async function togglePlayback() {
    if (!draft || !video) return;
    if (playing) { pause(); return; }
    if (position < draft.start_ms || position >= draft.end_ms) seek(draft.start_ms);
    playing = true;
    animation = requestAnimationFrame(animate);
    try { await Promise.all(Array.from((screen?.querySelectorAll('video') ?? []), (node) => node.play())); }
    catch (cause) { pause(); error = errorMessage(cause); }
  }
  function resize(key: 'x' | 'y' | 'w' | 'h', event: Event) {
    const value = Number((event.currentTarget as HTMLInputElement).value) / 100;
    if (!Number.isFinite(value)) return;
    patchLayer({ [key]: Math.max(key === 'w' || key === 'h' ? .02 : 0, Math.min(1, value)) });
  }
  function keyboard(event: KeyboardEvent) {
    if (event.target instanceof HTMLElement
      && (event.target.isContentEditable || event.target.closest('input, select, textarea, button, a'))) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
      event.preventDefault();
      travel(!event.shiftKey);
    } else if (event.code === 'Space') {
      event.preventDefault();
      void togglePlayback();
    } else if (draft && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
      event.preventDefault();
      seek(Math.max(draft.start_ms, Math.min(draft.end_ms, position + (event.key === 'ArrowRight' ? 33 : -33))));
    } else if (event.key === 'Delete' && active && active.kind !== 'video') {
      removeLayer();
    }
  }
  const limit = (value: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, value));

  function setTrim(key: 'start_ms' | 'end_ms', value: number) {
    if (!draft || !item) return;
    change((next) => {
      next[key] = key === 'start_ms'
        ? limit(Math.round(value), 0, next.end_ms - 100)
        : limit(Math.round(value), next.start_ms + 100, item!.source_duration_ms);
      const duration = next.end_ms - next.start_ms;
      for (const layer of next.document.layers) {
        if (layer.kind === 'video') continue;
        layer.start_ms = Math.min(layer.start_ms, duration - 1);
        if (layer.end_ms != null) layer.end_ms = Math.min(layer.end_ms, duration);
      }
    });
  }
  function setTime(key: 'start_ms' | 'end_ms', event: Event) {
    const seconds = (event.currentTarget as HTMLInputElement).valueAsNumber;
    if (Number.isFinite(seconds)) setTrim(key, seconds * 1000);
  }
  function startTrimDrag(event: PointerEvent, key: TrimDrag['key']) {
    if (!draft || !event.isPrimary || event.button !== 0) return;
    pause();
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    trimDrag = { key, pointer: event.pointerId, value: draft[key] };
  }
  function moveTrimDrag(event: PointerEvent) {
    const drag = trimDrag;
    if (!drag || drag.pointer !== event.pointerId || !draft || !item || !trimTrack) return;
    const bounds = trimTrack.getBoundingClientRect();
    const target = Math.round((event.clientX - bounds.left) / bounds.width * item.source_duration_ms);
    drag.value = drag.key === 'start_ms'
      ? limit(target, 0, draft.end_ms - 100)
      : limit(target, draft.start_ms + 100, item.source_duration_ms);
    seek(drag.value);
  }
  function endTrimDrag(event: PointerEvent, apply: boolean) {
    const drag = trimDrag;
    if (!drag || drag.pointer !== event.pointerId) return;
    trimDrag = undefined;
    if (apply) setTrim(drag.key, drag.value);
  }
  function geometry(layer: Layer): Geometry {
    return layerDrag?.id === layer.id ? layerDrag.value : { x: layer.x, y: layer.y, w: layer.w, h: layer.h };
  }
  function startLayerDrag(event: PointerEvent, mode: LayerDrag['mode']) {
    if (!active || !screen || !event.isPrimary || event.button !== 0) return;
    pause();
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    const original = geometry(active);
    layerDrag = {
      id: active.id, mode, pointer: event.pointerId, originX: event.clientX, originY: event.clientY,
      bounds: screen.getBoundingClientRect(), original, value: original
    };
  }
  function moveLayerDrag(event: PointerEvent) {
    const drag = layerDrag;
    if (!drag || drag.pointer !== event.pointerId) return;
    const {x, y, w, h} = drag.original;
    const dx = (event.clientX - drag.originX) / drag.bounds.width;
    const dy = (event.clientY - drag.originY) / drag.bounds.height;
    drag.value = drag.mode === 'move'
      ? {x: limit(x + dx, 0, 1 - w), y: limit(y + dy, 0, 1 - h), w, h}
      : {x, y, w: limit(w + dx, .02, 1 - x), h: limit(h + dy, .02, 1 - y)};
  }
  function endLayerDrag(event: PointerEvent, apply: boolean) {
    const drag = layerDrag;
    if (!drag || drag.pointer !== event.pointerId) return;
    layerDrag = undefined;
    if (apply && selected === drag.id) patchLayer(drag.value);
  }
</script>

<svelte:window onkeydown={keyboard} />

<svelte:head><title>{draft?.name ?? 'Editor'} · Clippo</title></svelte:head>

{#if item && draft}
  <a class="back-link" href="/projects/{item.project_id}">← Project</a>
  <div class="page-heading">
    <h1>{draft.name}</h1>
    <div class="actions">
      <span class="muted" role="status">{saving ? 'Saving…' : dirty ? 'Unsaved changes' : 'Saved'}</span>
      <button class="button compact" disabled={!undo.length} onclick={() => travel(true)}>Undo</button>
      <button class="button compact" disabled={!redo.length} onclick={() => travel(false)}>Redo</button>
      <button class="button" disabled={saving || (!dirty && item.persisted)} onclick={() => save(true)}>Save revision</button>
      <button class="button primary" disabled={exporting} onclick={exportClip}>Export MP4</button>
    </div>
  </div>
  {#if error}<p class="notice error" role="alert">{error} <button class="button compact" onclick={load}>Reload saved revision</button></p>{/if}
  {#if exportMessage}<p class="notice" role="status">{exportMessage}</p>{/if}
  <div class="editor-grid">
    <section class="panel workspace" aria-label="Editor preview">
      <div class="canvas-wrap">
        <div class="canvas" bind:this={screen} style:aspect-ratio={draft.document.aspect.replace(':', '/')} style:--ratio={draft.document.aspect.split(':').map(Number).reduce((a,b) => a / b)} style:background={draft.document.background}>
          {#each draft.document.layers as layer (layer.id)}
            {#if layer.kind === 'video' || (clipTime >= (layer.start_ms ?? 0) && clipTime < (layer.end_ms ?? draft.end_ms - draft.start_ms))}
              <div class="layer" style:left={`${geometry(layer).x * 100}%`} style:top={`${geometry(layer).y * 100}%`}
                style:width={`${geometry(layer).w * 100}%`} style:height={`${geometry(layer).h * 100}%`}
                style:background-color={layer.kind === 'text' && layer.background_style !== 'compact'
                  ? `rgb(0 0 0 / ${layer.background_opacity ?? 0}%)` : undefined}>
                {#if layer.kind === 'video'}
                  {#if primary === layer.id}
                    <!-- svelte-ignore a11y_media_has_caption -->
                    <video bind:this={video} src={api.asset(item.proxy_id)} playsinline preload="metadata"
                      style:object-fit={layer.fit} style:object-position={`${(layer.anchor_x ?? .5) * 100}% ${(layer.anchor_y ?? .5) * 100}%`}
                      style:transform={`scale(${layer.zoom ?? 1})`} onloadedmetadata={() => seek(position)}
                      ontimeupdate={timeUpdate} onended={pause}></video>
                  {:else}
                    <!-- svelte-ignore a11y_media_has_caption -->
                    <video src={api.asset(item.proxy_id)} playsinline muted preload="metadata"
                      style:object-fit={layer.fit} style:object-position={`${(layer.anchor_x ?? .5) * 100}% ${(layer.anchor_y ?? .5) * 100}%`}
                      style:transform={`scale(${layer.zoom ?? 1})`} onloadedmetadata={() => seek(position)}></video>
                  {/if}
                {:else if layer.kind === 'image'}
                  <img src="/api/v1/library/{layer.asset_id}/content" alt="" style:object-fit={layer.fit} />
                {:else if layer.background_style === 'compact'}
                  <span class="compact-title-text" style:color={layer.color} style:font-size={`${(layer.size ?? 42) / 7.2}cqw`}
                    style:background-color={`rgb(0 0 0 / ${layer.background_opacity ?? 0}%)`}>
                    <span class="compact-title-words">{layer.text}</span>
                  </span>
                {:else}
                  <span style:color={layer.color} style:font-size={`${(layer.size ?? 42) / 7.2}cqw`}>{layer.text}</span>
                {/if}
              </div>
            {/if}
          {/each}
          {#if item.persisted && item.document.captions && draft.document.captions}
            <img class="caption-frame" alt="" src="/api/v1/clips/{item.id}/caption-frame?revision={item.revision}&frame={frame}" />
          {/if}
          {#if activeBox}
            <div class="layer-outline" style:left={`${activeBox.x * 100}%`} style:top={`${activeBox.y * 100}%`}
              style:width={`${activeBox.w * 100}%`} style:height={`${activeBox.h * 100}%`}>
              <button type="button" class="layer-handle move-layer" aria-label="Drag selected layer"
                onpointerdown={(event) => startLayerDrag(event, 'move')} onpointermove={moveLayerDrag}
                onpointerup={(event) => endLayerDrag(event, true)} onlostpointercapture={(event) => endLayerDrag(event, false)}>✥</button>
              <button type="button" class="layer-handle resize-layer" aria-label="Resize selected layer"
                onpointerdown={(event) => startLayerDrag(event, 'resize')} onpointermove={moveLayerDrag}
                onpointerup={(event) => endLayerDrag(event, true)} onlostpointercapture={(event) => endLayerDrag(event, false)}>↘</button>
            </div>
          {/if}
        </div>
      </div>
      <div class="timeline stack">
        <div class="section-header">
          <button class="button compact" onclick={togglePlayback}>{playing ? 'Pause' : 'Play clip'}</button>
          <span class="mono muted">{timecode(clipTime)} / {timecode(Math.max(0, draft.end_ms - draft.start_ms))}</span>
        </div>
        <div class="trim-track" bind:this={trimTrack}>
          <div class="storyboard" style:--sprite={`url(/api/v1/sources/${item.source_id}/storyboard)`}>
            {#each stills as index (index)}
              <button type="button" class="still" style:background-position={`${index / 7 * 100}% center`}
                aria-label={`Seek to ${timecode(Math.floor(item.source_duration_ms * (index * 2 + 1) / 16))}`}
                onclick={() => seek(Math.floor(item!.source_duration_ms * (index * 2 + 1) / 16))}></button>
            {/each}
          </div>
          <span class="picked" style:left={`${trimStart}%`} style:width={`${trimEnd - trimStart}%`}></span>
          {#each [{key:'start_ms', label:'Drag trim start', point:trimStart}, {key:'end_ms', label:'Drag trim end', point:trimEnd}] as handle (handle.key)}
            <button type="button" class="trim-handle" aria-label={handle.label} style:left={`${handle.point}%`}
              onpointerdown={(event) => startTrimDrag(event, handle.key as TrimDrag['key'])} onpointermove={moveTrimDrag}
              onpointerup={(event) => endTrimDrag(event, true)} onlostpointercapture={(event) => endTrimDrag(event, false)}></button>
          {/each}
        </div>
        <label>Playhead <input type="range" min="0" max={item.source_duration_ms} value={position}
          oninput={(event) => seek(Number(event.currentTarget.value))} /></label>
      </div>
    </section>
    <aside class="panel stack">
      <h2>Clip settings</h2>
      <label class="field"><span>Clip name</span><input value={draft.name} maxlength="120"
        onchange={(event) => change((next) => { next.name = event.currentTarget.value; })} /></label>
      <div class="time-fields">
        <label class="field"><span>Source start (s)</span><input type="number" min="0" step=".001" value={draft.start_ms / 1000} onchange={(event) => setTime('start_ms', event)} /></label>
        <label class="field"><span>Source end (s)</span><input type="number" max={item.source_duration_ms / 1000} step=".001" value={draft.end_ms / 1000} onchange={(event) => setTime('end_ms', event)} /></label>
      </div>
      <div class="time-fields">
        <label class="field"><span>Aspect ratio</span><select value={draft.document.aspect} onchange={(event) => {
          const value = event.currentTarget.value as Document['aspect'];
          change((next) => { next.document.aspect = value; });
        }}>{#each ['9:16','16:9','1:1','4:5'] as aspect (aspect)}<option>{aspect}</option>{/each}</select></label>
        <label class="field"><span>Background</span><input type="color" value={draft.document.background}
          onchange={(event) => change((next) => { next.document.background = event.currentTarget.value; })} /></label>
      </div>
      <h2>Layers</h2>
      <div class="actions">
        <button class="button compact" disabled={draft.document.layers.length >= 12 || draft.document.layers.filter((layer) => layer.kind === 'video').length >= 3}
          onclick={() => addLayer('video')}>Add video region</button>
        <button class="button compact" disabled={draft.document.layers.length >= 12} onclick={() => addLayer('text')}>Add text</button>
      </div>
      <label class="field"><span>Add image</span><input type="file" accept="image/png,image/jpeg,image/webp" onchange={importImage} disabled={draft.document.layers.length >= 12} /></label>
      <label class="field"><span>Selected layer</span><select bind:value={selected}>
        {#each draft.document.layers as layer, index (layer.id)}<option value={layer.id}>{index + 1} · {layer.kind}</option>{/each}
      </select></label>
      {#if active}
        <div class="actions">
          <button class="button compact" onclick={() => moveLayer(-1)}>Send backward</button>
          <button class="button compact" onclick={() => moveLayer(1)}>Bring forward</button>
          <button class="button compact" onclick={removeLayer}>Remove layer</button>
        </div>
        <div class="time-fields">
          {#each coordinates as key (key)}
            <label class="field"><span>{{x:'Left',y:'Top',w:'Width',h:'Height'}[key]} (%)</span>
              <input type="number" min="0" max="100" value={Math.round((active[key] ?? 0) * 100)} onchange={(event) => resize(key, event)} /></label>
          {/each}
        </div>
        {#if active.kind === 'text'}
          <label class="field"><span>Overlay text</span><input value={active.text} maxlength="400" onchange={(event) => patchLayer({text:event.currentTarget.value})} /></label>
          <label class="field"><span>Text color</span><input type="color" value={active.color} onchange={(event) => patchLayer({color:event.currentTarget.value})} /></label>
          <label class="field"><span>Text size</span>
            <input type="number" min="12" max="160" value={active.size ?? 42}
              onchange={(event) => { if (event.currentTarget.validity.valid && event.currentTarget.value) patchLayer({size:event.currentTarget.valueAsNumber}); }} />
          </label>
          <label class="field"><span>Text background</span>
            <select value={active.background_style ?? 'full'}
              onchange={(event) => patchLayer({background_style:event.currentTarget.value as Layer['background_style']})}>
              <option value="full">Full width</option><option value="compact">Compact strip</option>
            </select>
          </label>
          <label class="field"><span>Text background opacity ({active.background_opacity ?? 0}%)</span>
            <input type="range" min="0" max="100" value={active.background_opacity ?? 0}
              onchange={(event) => patchLayer({background_opacity:event.currentTarget.valueAsNumber})} />
          </label>
        {:else}
          <label class="field"><span>Fit</span><select value={active.fit} onchange={(event) => patchLayer({fit:event.currentTarget.value as Layer['fit']})}>
            <option value="cover">Cover</option><option value="contain">Contain</option>
          </select></label>
          {#if active.kind === 'video'}
            <div class="time-fields">
              <label class="field"><span>Zoom</span><input type="number" min="1" max="3" step=".05" value={active.zoom} onchange={(event) => patchLayer({zoom:event.currentTarget.valueAsNumber})} /></label>
              <label class="field"><span>Crop X</span><input type="number" min="0" max="1" step=".05" value={active.anchor_x} onchange={(event) => patchLayer({anchor_x:event.currentTarget.valueAsNumber})} /></label>
              <label class="field"><span>Crop Y</span><input type="number" min="0" max="1" step=".05" value={active.anchor_y} onchange={(event) => patchLayer({anchor_y:event.currentTarget.valueAsNumber})} /></label>
            </div>
          {/if}
        {/if}
        {#if active.kind !== 'video'}
          <div class="time-fields">
            <label class="field"><span>Overlay in (s)</span><input type="number" min="0" step=".01" value={(active.start_ms ?? 0) / 1000} onchange={(event) => patchLayer({start_ms:Math.round(event.currentTarget.valueAsNumber * 1000)})} /></label>
            <label class="field"><span>Overlay out (s)</span><input type="number" min="0" step=".01" value={active.end_ms == null ? '' : active.end_ms / 1000} placeholder="End of clip" onchange={(event) => patchLayer({end_ms:event.currentTarget.value ? Math.round(event.currentTarget.valueAsNumber * 1000) : null})} /></label>
          </div>
        {/if}
      {/if}
      <form class="stack" onsubmit={saveTemplate}>
        <label class="field"><span>Save as template</span><input bind:value={templateName} maxlength="120" placeholder="Template name" /></label>
        <button class="button compact" disabled={!templateName.trim() || saving}>Save template</button>
      </form>
      <CaptionControls sourceId={item.source_id} style={draft.document.captions}
        onChange={(value) => change((next) => { next.document.captions = value; })} />
      {#if item.persisted && item.document.captions}
        <div class="actions">
          <a class="button compact" href="/api/v1/clips/{item.id}/caption-file?format=srt" download>Download SRT</a>
          <a class="button compact" href="/api/v1/clips/{item.id}/caption-file?format=vtt" download>Download VTT</a>
        </div>
      {/if}
    </aside>
  </div>
{:else if error}
  <p class="notice error" role="alert">{error}</p>
{:else}
  <p class="muted" role="status">Loading editor…</p>
{/if}

<style>
  .canvas-wrap { display: grid; place-items: center; background: #0a0b10; padding: .75rem; }
  .canvas { position: relative; width: min(100%, calc(min(53vh, 32rem) * var(--ratio))); overflow: hidden; container-type: inline-size; }
  .layer { display: grid; place-items: center; position: absolute; overflow: hidden; }
  .layer video, .layer img { width: 100%; height: 100%; min-height: 0; }
  .caption-frame { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .layer span { overflow-wrap: anywhere; text-align: center; }
  .timeline label { flex-wrap: wrap; }
  .layer-outline { position: absolute; outline: 1px solid var(--accent); pointer-events: none; z-index: 1; }
  .layer-handle, .trim-handle { pointer-events: auto; touch-action: none; background: var(--accent); color: #16151f; border-radius: .3rem; }
  .layer-handle { position: absolute; width: 1.55rem; height: 1.55rem; }
  .move-layer { top: .12rem; left: .12rem; cursor: move; }
  .resize-layer { right: .12rem; bottom: .12rem; cursor: nwse-resize; }
  .trim-track { position: relative; }
  .storyboard { display: flex; overflow: hidden; border-radius: .4rem; background: #101116; }
  .still { width: 12.5%; aspect-ratio: 16/9; background-image: var(--sprite); background-size: 800% 100%; }
  .picked { position: absolute; top: 0; bottom: 0; border-block: 2px solid var(--accent); background: #a694ff33; pointer-events: none; }
  .trim-handle { position: absolute; top: -2px; bottom: -2px; transform: translateX(-50%); width: .48rem; cursor: ew-resize; }
</style>

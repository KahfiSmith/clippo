<script lang="ts">
  import { onMount } from 'svelte';
  import { errorMessage, request, requestRaw, send } from './api/client';
  import type { Clip } from './api/client';
  import type { components } from './api/schema';

  type Template = components['schemas']['TemplateView'];
  type Applied = components['schemas']['Applied'];
  let { clips, onChanged }: { clips: Clip[]; onChanged: () => Promise<void> } = $props();
  let selected = $state<string[]>([]);
  let templates = $state<Template[]>([]);
  let template = $state('');
  let resolution = $state<720 | 1080>(720);
  let username = $state('');
  let channel_name = $state('');
  let episode = $state('');
  let busy = $state(false);
  let error = $state('');
  let message = $state('');
  let preview = $state<Applied[]>([]);
  let image = $state('');
  let previewClip = $state('');
  let generation = 0;
  const templateVersion = $derived(templates.find((item) => item.id === template)?.version);
  const targets = $derived(clips.filter((clip) => selected.includes(clip.id)).map((clip) => ({
    clip_id: clip.id, expected_revision: clip.revision
  })));

  async function perform(task: () => Promise<void>) {
    busy = true; error = ''; message = '';
    try { await task(); } catch (cause) { error = errorMessage(cause); } finally { busy = false; }
  }
  async function loadTemplates() {
    templates = await request<Template[]>('/templates');
    template ||= templates[0]?.id ?? '';
  }
  onMount(() => { void perform(loadTemplates); });
  function resetPreview() {
    generation++;
    preview = [];
    image = '';
    previewClip = '';
  }
  async function renderPreview(id: string) {
    const target = targets.find((item) => item.clip_id === id);
    if (!target) return;
    const stamp = generation;
    const response = await requestRaw(`/templates/${template}/preview-frame`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip: target, expected_version: templateVersion,
        variables: { username, channel_name, episode } })
    });
    const blob = await response.blob();
    const result = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(new Error('Could not load the preview image.'));
      reader.readAsDataURL(blob);
    });
    if (generation === stamp) {
      image = result;
      previewClip = id;
    }
  }
  function apply(dryRun: boolean) {
    void perform(async () => {
      const stamp = generation;
      const items = await send<Applied[]>('POST', `/templates/${template}/apply?preview=${dryRun}`, {
        clips: targets, expected_version: templateVersion, variables: { username, channel_name, episode }
      });
      if (dryRun) {
        if (generation !== stamp) return;
        preview = items;
        if (items[0]) await renderPreview(items[0].clip_id);
      } else {
        resetPreview();
        message = `Applied template to ${items.length} clips.`;
        await onChanged();
      }
    });
  }
  function exportBatch() {
    void perform(async () => {
      const exports = await send<components['schemas']['ExportView'][]>('POST', '/exports/batch', {
        clips: targets.map((target) => ({ ...target, resolution }))
      });
      message = `${exports.length} exports available in the project queue.`;
      await onChanged();
    });
  }
</script>

<section class="panel stack exports-panel">
  <h2>Batch actions</h2>
  <div class="clip-options">
    {#each clips as clip (clip.id)}
      <label><input type="checkbox" value={clip.id} bind:group={selected} onchange={resetPreview} /> {clip.name}</label>
    {/each}
  </div>
  <div class="time-fields">
    <label class="field"><span>Template</span><select bind:value={template} onchange={resetPreview}>
      {#each templates as item (item.id)}<option value={item.id}>{item.name} · v{item.version}</option>{/each}
    </select></label>
    <label class="field"><span>Export profile</span><select bind:value={resolution}>
      <option value={720}>720p</option><option value={1080}>1080p</option>
    </select></label>
  </div>
  <details>
    <summary>Template variables</summary>
    <div class="time-fields">
      <label class="field"><span>Username</span><input bind:value={username} oninput={resetPreview} maxlength="100" /></label>
      <label class="field"><span>Channel name</span><input bind:value={channel_name} oninput={resetPreview} maxlength="100" /></label>
      <label class="field"><span>Episode</span><input bind:value={episode} oninput={resetPreview} maxlength="100" /></label>
    </div>
  </details>
  {#if preview.length}
    <ul class="muted">
      {#each preview as item (item.clip_id)}
        <li>{clips.find((clip) => clip.id === item.clip_id)?.name} · {item.aspect} · {item.layers} layers{item.caption_effect ? ` · ${item.caption_effect}` : ''}</li>
      {/each}
    </ul>
    <label class="field"><span>Visual preview clip</span><select value={previewClip} disabled={busy}
      onchange={(event) => {
        const id = event.currentTarget.value;
        void perform(() => renderPreview(id));
      }}>
      {#each preview as item (item.clip_id)}
        <option value={item.clip_id}>{clips.find((clip) => clip.id === item.clip_id)?.name}</option>
      {/each}
    </select></label>
    {#if image}<img class="template-preview" src={image} alt="Rendered template preview" />{/if}
  {/if}
  <div class="actions">
    <button class="button compact" onclick={() => perform(loadTemplates)} disabled={busy}>Refresh templates</button>
    <button class="button compact" onclick={() => apply(true)} disabled={busy || !targets.length || !template}>Preview template</button>
    <button class="button compact" onclick={() => apply(false)} disabled={busy || !preview.length}>Apply template</button>
    <button class="button primary" onclick={exportBatch} disabled={busy || !targets.length}>Export selected</button>
  </div>
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  {#if message}<p class="notice" role="status">{message}</p>{/if}
</section>

<style>
  .clip-options { display: flex; flex-wrap: wrap; gap: .7rem 1.15rem; }
  input[type='checkbox'] { accent-color: var(--accent); }
  .template-preview { max-width: min(100%, 400px); max-height: 55vh; border-radius: .45rem; }
  summary { font-size: .85rem; cursor: pointer; }
</style>

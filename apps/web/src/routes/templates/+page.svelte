<script lang="ts">
  import { onMount } from 'svelte';
  import { errorMessage, request, send } from '#lib/api/client.ts';
  import type { components } from '#lib/api/schema.d.ts';

  type Template = components['schemas']['TemplateView'];
  let templates = $state<Template[]>([]);
  let selected = $state<Template>();
  let name = $state('');
  let layout = $state('');
  let busy = $state(false);
  let error = $state('');

  function select(item: Template) {
    selected = item;
    name = item.name;
    layout = JSON.stringify(item.layout, null, 2);
  }
  async function perform(task: () => Promise<void>) {
    busy = true; error = '';
    try { await task(); } catch (cause) { error = errorMessage(cause); } finally { busy = false; }
  }
  async function load() {
    templates = await request<Template[]>('/templates');
  }
  onMount(() => { void perform(load); });
  function blank() {
    selected = undefined;
    name = 'New template';
    layout = JSON.stringify({ schema_version: 1, aspect: '9:16', layers: [{ id: 'video', kind: 'video' }] }, null, 2);
  }
  function save(event: SubmitEvent) {
    event.preventDefault();
    void perform(async () => {
      const body = { name, layout: JSON.parse(layout) };
      const item = selected && !selected.builtin
        ? await send<Template>('PUT', `/templates/${selected.id}`, {...body, expected_version: selected.version})
        : await send<Template>('POST', '/templates', body);
      await load();
      select(item);
    });
  }
  function duplicate(item: Template) {
    void perform(async () => {
      const result = await send<Template>('POST', '/templates', {name: `${item.name} copy`, layout: item.layout});
      await load(); select(result);
    });
  }
  function archive(item: Template) {
    void perform(async () => {
      await send('DELETE', `/templates/${item.id}`, {});
      if (selected?.id === item.id) blank();
      await load();
    });
  }
  function exportJson(item: Template) {
    const file = new Blob([JSON.stringify({name:item.name, layout:item.layout}, null, 2)], {type:'application/json'});
    const url = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = url; link.download = `clippo-template-${item.id}.json`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function importJson(event: Event) {
    const field = event.currentTarget as HTMLInputElement;
    const file = field.files?.[0];
    if (!file) return;
    void perform(async () => {
      try {
        let item: Template;
        if (file.name.toLowerCase().endsWith('.zip')) {
          item = await request<Template>('/templates/bundle', {
            method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file
          });
        } else {
          if (file.size > 128 * 1024) throw new Error('Choose a template JSON file up to 128 KiB.');
          item = await send<Template>('POST', '/templates', JSON.parse(await file.text()));
        }
        await load(); select(item);
      } finally { field.value = ''; }
    });
  }
</script>

<svelte:head><title>Templates · Clippo</title></svelte:head>
<div class="page-heading"><h1>Templates</h1><button class="button primary" onclick={blank}>New template</button></div>
{#if error}<p class="notice error" role="alert">{error}</p>{/if}
<section class="panel stack">
  <label class="field"><span>Import template</span><input type="file" accept=".json,.zip" onchange={importJson} disabled={busy} /></label>
  {#each templates as item (item.id)}
    <div class="section-header">
      <div><strong>{item.name}</strong><small>{item.layout.aspect} · v{item.version}</small></div>
      <div class="actions">
        <button class="button compact" onclick={() => select(item)}>Open</button>
        <button class="button compact" disabled={busy} onclick={() => duplicate(item)}>Duplicate</button>
        <button class="button compact" onclick={() => exportJson(item)}>Download JSON</button>
        <a class="button compact" href="/api/v1/templates/{item.id}/bundle" download>Download bundle</a>
        {#if !item.builtin}<button class="button compact" disabled={busy} onclick={() => archive(item)}>Archive</button>{/if}
      </div>
    </div>
  {/each}
</section>
{#if layout}
  <form class="panel stack template-form" onsubmit={save}>
    <h2>{selected?.name ?? 'New template'}</h2>
    <label class="field"><span>Template name</span><input bind:value={name} maxlength="120" required /></label>
    <label class="field"><span>Layout JSON</span><textarea bind:value={layout} rows="14" required></textarea></label>
    <div class="actions"><button class="button primary" disabled={busy}>{selected && !selected.builtin ? 'Save new version' : 'Create template'}</button></div>
  </form>
{/if}

<style>
  .template-form { margin-top: 1rem; }
  textarea { background: var(--field); padding: .6rem; border: 1px solid var(--border); border-radius: .4rem; font: .8rem monospace; }
</style>

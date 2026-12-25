<script lang="ts">
  import { onMount } from 'svelte';
  import { errorMessage, request, send } from '#lib/api/client.ts';
  import type { components } from '#lib/api/schema.d.ts';
  type Cleanup = components['schemas']['CleanupPreview'];
  type ExportFolder = components['schemas']['ExportFolderSettings'];
  type Diagnostics = { tools: Record<string, boolean>; used_bytes: number; free_bytes: number; offline_asr: boolean };
  let diagnostics = $state<Diagnostics>();
  let cleanup = $state<Cleanup>();
  let exportDir = $state('');
  let autoSave = $state(true);
  let busy = $state(false);
  let error = $state('');
  let message = $state('');
  const size = (bytes: number) => `${(bytes / 1024 ** 2).toLocaleString(undefined, { maximumFractionDigits: 1 })} MiB`;

  async function perform(task: () => Promise<void>) {
    busy = true; error = '';
    try { await task(); } catch (cause) { error = errorMessage(cause); } finally { busy = false; }
  }
  async function inspect() {
    const [diag, clean, folder] = await Promise.all([
      request<Diagnostics>('/diagnostics'),
      request<Cleanup>('/storage/cleanup'),
      request<ExportFolder>('/settings/export-folder')
    ]);
    diagnostics = diag;
    cleanup = clean;
    exportDir = folder.export_dir ?? '';
    autoSave = folder.auto_save;
  }
  function saveFolder(event: SubmitEvent) {
    event.preventDefault();
    void perform(async () => {
      const saved = await send<ExportFolder>('PUT', '/settings/export-folder', {
        export_dir: exportDir.trim() || null,
        auto_save: autoSave
      });
      exportDir = saved.export_dir ?? '';
      autoSave = saved.auto_save;
      message = saved.export_dir
        ? `Export folder set to ${saved.export_dir}.`
        : 'Export folder cleared. Use Download MP4 to save clips through your browser.';
    });
  }
  onMount(() => { void perform(inspect); });
  function clear() {
    const current = cleanup;
    if (!current?.items.length || current.active) return;
    void perform(async () => {
      const removed = await send<Cleanup>('POST', '/storage/cleanup', {stamp:current.stamp});
      message = `Removed ${removed.items.length} unreferenced files (${size(removed.bytes)}).`;
      await inspect();
    });
  }
</script>

<svelte:head><title>Settings · Clippo</title></svelte:head>
<div class="page-heading"><h1>Settings</h1><button class="button" disabled={busy} onclick={() => perform(inspect)}>Refresh diagnostics</button></div>
{#if error}<p class="notice error" role="alert">{error}</p>{/if}
{#if diagnostics}
  <section class="panel stack">
    <h2>Local environment</h2>
    <ul>
      {#each Object.entries(diagnostics.tools) as [name, ready] (name)}
        <li>{name} · {ready ? 'Available' : 'Unavailable'}</li>
      {/each}
      <li>Offline transcription · {diagnostics.offline_asr ? 'Available' : 'Model unavailable'}</li>
      <li>Managed media · {size(diagnostics.used_bytes)}</li>
      <li>Free disk · {size(diagnostics.free_bytes)}</li>
    </ul>
    <h2>Export folder</h2>
    <p class="muted">Save finished Clippo MP4s directly to a folder of your choice without changing your browser’s default Downloads folder.</p>
    <form class="stack" onsubmit={saveFolder}>
      <label class="field">
        <span>Destination folder (full path)</span>
        <input type="text" placeholder="/home/user/Videos/Clippo" bind:value={exportDir} disabled={busy} />
      </label>
      <label class="folder-check">
        <input type="checkbox" bind:checked={autoSave} disabled={busy} />
        <span>Automatically copy finished exports to this folder</span>
      </label>
      <div class="actions">
        {#if exportDir.trim()}
          <button class="button" type="button" disabled={busy} onclick={() => {
            exportDir = '';
            void perform(async () => {
              await send<ExportFolder>('PUT', '/settings/export-folder', { export_dir: null, auto_save: autoSave });
              message = 'Export folder cleared.';
            });
          }}>Clear folder</button>
        {/if}
        <button class="button primary" type="submit" disabled={busy}>Save folder</button>
      </div>
    </form>
    {#if cleanup}
      <h2>Storage cleanup</h2>
      {#if cleanup.active}
        <p class="muted">Wait for the processing queue before removing unreferenced files.</p>
      {:else if cleanup.items.length}
        <ul>{#each cleanup.items as item (item.path)}<li>{item.path} · {size(item.bytes)}</li>{/each}</ul>
        <button class="button" disabled={busy} onclick={clear}>Remove {cleanup.items.length} unreferenced files</button>
      {:else}
        <p class="muted">No unreferenced render files are eligible for cleanup.</p>
      {/if}
    {/if}
    {#if message}<p class="notice" role="status">{message}</p>{/if}
  </section>
{/if}

<style>
  .folder-check { display: flex; align-items: center; gap: .5rem; font-size: .88rem; }
  .folder-check input { width: auto; min-height: auto; }
  .actions { justify-content: start; }
</style>

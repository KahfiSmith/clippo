<script lang="ts">
  import { onMount } from 'svelte';
  import { api, errorMessage, request, send, type Project } from '#lib/api/client.ts';
  import type { components } from '#lib/api/schema.d.ts';

  let projects = $state<Project[]>([]);
  let trash = $state<Project[]>([]);
  let showTrash = $state(false);
  let loading = $state(true);
  let busy = $state(false);
  let error = $state('');
  let message = $state('');
  let renaming = $state<Project>();
  let deleting = $state<Project>();
  let name = $state('');
  let confirmed = $state('');
  const date = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
  async function load() {
    loading = true;
    try {
      [projects, trash] = await Promise.all([api.projects(), request<Project[]>('/projects?trash=true')]);
    } catch (cause) { error = errorMessage(cause); } finally { loading = false; }
  }

  async function perform(action: () => Promise<void>) {
    if (busy) return;
    busy = true;
    error = '';
    message = '';
    try { await action(); await load(); }
    catch (cause) { error = errorMessage(cause); }
    finally { busy = false; }
  }

  function rename(event: SubmitEvent) {
    event.preventDefault();
    const project = renaming;
    if (!project || !name.trim()) return;
    void perform(async () => {
      await send('PATCH', `/projects/${project.id}`, {name});
      renaming = undefined;
    });
  }

  function lifecycle(project: Project, operation: 'trash' | 'restore') {
    void perform(async () => {
      await send('POST', `/projects/${project.id}/${operation}`, {});
      message = operation === 'trash' ? 'Project moved to Trash.' : 'Project restored.';
    });
  }

  function purge(event: SubmitEvent) {
    event.preventDefault();
    const project = deleting;
    if (!project || confirmed !== project.name) return;
    void perform(async () => {
      const result = await send<components['schemas']['PurgeResult']>('DELETE', `/projects/${project.id}`, {
        confirm_name: confirmed
      });
      message = result.unavailable
        ? `Project deleted. ${result.unavailable} media files could not be removed.`
        : 'Project deleted and its managed media removed.';
      deleting = undefined;
    });
  }

  onMount(() => { void load(); });
</script>

<svelte:head><title>Projects · Clippo</title></svelte:head>

<div class="page-heading">
  <h1>Projects</h1>
  <a href="/projects/new" class="button primary"><span aria-hidden="true">+</span> New project</a>
</div>

{#if error}<p class="notice error" role="alert">{error} <button class="button compact" onclick={load}>Retry</button></p>{/if}
{#if message}<p class="notice" role="status">{message}</p>{/if}
{#if loading}
  <p role="status" class="muted">Loading projects…</p>
{:else if projects.length}
  <div class="list-panel">
    {#each projects as project (project.id)}
      <div class="managed-row">
        <a class="project-row" href="/projects/{project.id}">
          <span class="project-icon" aria-hidden="true">▸</span>
          <span><strong>{project.name}</strong><small>Created {date.format(new Date(project.created_at))}</small></span>
          <span class="muted row-arrow" aria-hidden="true">→</span>
        </a>
        <div class="actions">
          <button class="button compact" disabled={busy} onclick={() => { renaming = project; name = project.name; }}>Rename</button>
          <button class="button compact" disabled={busy} onclick={() => lifecycle(project, 'trash')}>Move to Trash</button>
        </div>
      </div>
    {/each}
  </div>
{:else}
  <section class="panel empty-state">
    <span class="project-icon" aria-hidden="true">▸</span>
    <h2>No projects yet</h2>
    <p class="muted">Create a project to import and trim a video from this device.</p>
  </section>
{/if}

{#if renaming}
  <form class="panel stack management" onsubmit={rename}>
    <h2>Rename {renaming.name}</h2>
    <label class="field"><span>New project name</span><input bind:value={name} required maxlength="120" /></label>
    <div class="actions">
      <button type="button" class="button" onclick={() => { renaming = undefined; }}>Cancel</button>
      <button class="button primary" disabled={busy || !name.trim()}>Save name</button>
    </div>
  </form>
{/if}

{#if trash.length || showTrash}
  <section class="panel stack management">
    <div class="section-header"><h2>Trash</h2>
      <button class="button compact" aria-expanded={showTrash} onclick={() => { showTrash = !showTrash; }}>
        {showTrash ? 'Close Trash' : `Open Trash (${trash.length})`}
      </button>
    </div>
    {#if showTrash}
      {#each trash as project (project.id)}
        <div class="section-header">
          <strong>{project.name}</strong>
          <div class="actions">
            <button class="button compact" disabled={busy} onclick={() => lifecycle(project, 'restore')}>Restore</button>
            <button class="button compact" disabled={busy} onclick={() => { deleting = project; confirmed = ''; }}>Delete permanently</button>
          </div>
        </div>
      {:else}
        <p class="muted">Trash is empty.</p>
      {/each}
    {/if}
  </section>
{/if}

{#if deleting}
  <form class="panel stack management" onsubmit={purge}>
    <h2>Permanently delete {deleting.name}?</h2>
    <p class="muted">This removes its managed source copies, transcripts, clips, analysis history, and exports from Clippo.</p>
    <label class="field"><span>Type the project name to confirm</span><input bind:value={confirmed} maxlength="120" required /></label>
    <div class="actions">
      <button type="button" class="button" onclick={() => { deleting = undefined; }}>Cancel</button>
      <button class="button primary" disabled={busy || confirmed !== deleting.name}>Confirm permanent deletion</button>
    </div>
  </form>
{/if}

<style>
  .managed-row { display: flex; align-items: center; justify-content: space-between; gap: .4rem; padding-right: .8rem; }
  .managed-row + .managed-row { border-top: 1px solid var(--border); }
  .managed-row .project-row { flex: 1; min-width: 0; }
  .management { margin-top: 1rem; }
  @media (max-width: 600px) { .managed-row { flex-wrap: wrap; padding: 0 .4rem .4rem; } }
</style>

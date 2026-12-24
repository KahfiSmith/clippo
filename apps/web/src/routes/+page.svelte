<script lang="ts">
  import { onMount, tick } from 'svelte';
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
  let deletion = $state<{ projects: Project[]; bulk: boolean }>();
  let selectedIds = $state(new Set<string>());
  let deletionErrors = $state<{ id: string; name: string; reason: string }[]>([]);
  let confirmationInput: HTMLInputElement | undefined = $state();
  let name = $state('');
  let confirmed = $state('');
  const selected = $derived(trash.filter(({ id }) => selectedIds.has(id)));
  const allSelected = $derived(trash.length > 0 && selected.length === trash.length);
  const confirmation = $derived(deletion?.bulk ? 'DELETE' : deletion?.projects[0].name);
  const date = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
  async function load() {
    loading = true;
    try {
      [projects, trash] = await Promise.all([api.projects(), request<Project[]>('/projects?trash=true')]);
      const remaining = new Set(trash.map(({ id }) => id));
      selectedIds = new Set([...selectedIds].filter((id) => remaining.has(id)));
    } catch (cause) { error = errorMessage(cause); } finally { loading = false; }
  }

  async function perform(action: () => Promise<void>) {
    if (busy) return;
    busy = true;
    error = '';
    message = '';
    deletionErrors = [];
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

  function toggleProject(id: string, checked: boolean) {
    const next = new Set(selectedIds);
    if (checked) next.add(id);
    else next.delete(id);
    selectedIds = next;
  }

  async function confirmDeletion(projects: Project[], bulk: boolean) {
    if (busy || !projects.length) return;
    deletion = { projects, bulk };
    confirmed = '';
    await tick();
    confirmationInput?.focus();
  }

  function purge(event: SubmitEvent) {
    event.preventDefault();
    const batch = deletion;
    if (!batch || confirmed !== confirmation) return;
    void perform(async () => {
      const removedIds = new Set<string>();
      let unavailable = 0;
      for (const project of batch.projects) {
        try {
          const result = await send<components['schemas']['PurgeResult']>('DELETE', `/projects/${project.id}`, {
            confirm_name: project.name
          });
          removedIds.add(project.id);
          unavailable += result.unavailable;
        } catch (cause) {
          deletionErrors.push({ id: project.id, name: project.name, reason: errorMessage(cause) });
        }
      }
      selectedIds = new Set([...selectedIds].filter((id) => !removedIds.has(id)));
      const count = removedIds.size;
      if (count) {
        message = count === 1 ? '1 project permanently deleted.' : `${count} projects permanently deleted.`;
        if (unavailable) message += ` Media files that could not be removed: ${unavailable}.`;
      }
      if (batch.bulk || count) deletion = undefined;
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
{#if deletionErrors.length}
  <div class="notice error" role="alert">
    <p>Could not permanently delete the following projects.</p>
    <ul>
      {#each deletionErrors as item (item.id)}<li><strong>{item.name}</strong> · {item.reason}</li>{/each}
    </ul>
  </div>
{/if}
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
      <button class="button compact" aria-expanded={showTrash} disabled={busy} onclick={() => { showTrash = !showTrash; deletion = undefined; }}>
        {showTrash ? 'Close Trash' : `Open Trash (${trash.length})`}
      </button>
    </div>
    {#if showTrash}
      {#if trash.length}
        <div class="section-header">
          <label class="trash-choice">
            <input
              type="checkbox" checked={allSelected} indeterminate={!allSelected && selected.length > 0}
              disabled={busy || !!deletion}
              onchange={(event) => { selectedIds = new Set(event.currentTarget.checked ? trash.map(({ id }) => id) : []); }}
            />
            <span>Select all</span>
          </label>
          <button class="button compact" disabled={busy || !!deletion || !selected.length} onclick={() => confirmDeletion(selected, true)}>
            Delete selected ({selected.length})
          </button>
        </div>
      {/if}
      {#each trash as project (project.id)}
        <div class="section-header">
          <label class="trash-choice">
            <input
              type="checkbox" checked={selectedIds.has(project.id)} disabled={busy || !!deletion}
              onchange={(event) => toggleProject(project.id, event.currentTarget.checked)}
            />
            <strong>{project.name}</strong>
          </label>
          <div class="actions">
            <button class="button compact" disabled={busy || !!deletion} onclick={() => lifecycle(project, 'restore')}>Restore</button>
            <button class="button compact" disabled={busy || !!deletion} onclick={() => confirmDeletion([project], false)}>Delete permanently</button>
          </div>
        </div>
      {:else}
        <p class="muted">Trash is empty.</p>
      {/each}
      {#if deletion}
        <form class="stack purge-confirmation" onsubmit={purge}>
          <h3>{deletion.bulk ? `Permanently delete ${deletion.projects.length} selected ${deletion.projects.length === 1 ? 'project' : 'projects'}?` : `Permanently delete ${deletion.projects[0].name}?`}</h3>
          {#if deletion.bulk}
            <ul>
              {#each deletion.projects as project (project.id)}<li>{project.name}</li>{/each}
            </ul>
          {/if}
          <p class="muted">This removes managed source copies, transcripts, clips, analysis history, and exports from Clippo.</p>
          <label class="field">
            <span>{deletion.bulk ? 'Type DELETE to confirm' : 'Type the project name to confirm'}</span>
            <input bind:this={confirmationInput} bind:value={confirmed} maxlength="120" autocomplete="off" disabled={busy} required />
          </label>
          <div class="actions">
            <button type="button" class="button" disabled={busy} onclick={() => { deletion = undefined; }}>Cancel</button>
            <button class="button primary" disabled={busy || confirmed !== confirmation}>
              {busy ? 'Deleting…' : 'Confirm permanent deletion'}
            </button>
          </div>
        </form>
      {/if}
    {/if}
  </section>
{/if}

<style>
  .managed-row { display: flex; align-items: center; justify-content: space-between; gap: .4rem; padding-right: .8rem; }
  .managed-row + .managed-row { border-top: 1px solid var(--border); }
  .managed-row .project-row { flex: 1; min-width: 0; }
  .management { margin-top: 1rem; }
  .trash-choice { display: flex; align-items: center; gap: .5rem; overflow-wrap: anywhere; }
  .purge-confirmation { border-top: 1px solid var(--border); padding-top: 1rem; }
  @media (max-width: 600px) { .managed-row { flex-wrap: wrap; padding: 0 .4rem .4rem; } }
</style>

<script lang="ts">
  import { onMount } from 'svelte';
  import { api, errorMessage, type Project } from '#lib/api/client.ts';

  let projects = $state<Project[]>([]);
  let loading = $state(true);
  let error = $state('');
  const date = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

  async function load() {
    loading = true;
    error = '';
    try {
      projects = await api.projects();
    } catch (cause) {
      error = errorMessage(cause);
    } finally {
      loading = false;
    }
  }

  onMount(() => { void load(); });
</script>

<svelte:head><title>Projects · Clippo</title></svelte:head>

<div class="page-heading">
  <h1>Projects</h1>
  <a href="/projects/new" class="button primary"><span aria-hidden="true">+</span> New project</a>
</div>

{#if loading}
  <p role="status" class="muted">Loading projects…</p>
{:else if error}
  <p class="notice error" role="alert">{error} <button class="button compact" onclick={load}>Retry</button></p>
{:else if projects.length}
  <div class="list-panel">
    {#each projects as project (project.id)}
      <a class="project-row" href="/projects/{project.id}">
        <span class="project-icon" aria-hidden="true">▸</span>
        <span><strong>{project.name}</strong><small>Created {date.format(new Date(project.created_at))}</small></span>
        <span class="muted row-arrow" aria-hidden="true">→</span>
      </a>
    {/each}
  </div>
{:else}
  <section class="panel empty-state">
    <span class="project-icon" aria-hidden="true">▸</span>
    <h2>No projects yet</h2>
    <p class="muted">Create a project to import and trim a video from this device.</p>
  </section>
{/if}

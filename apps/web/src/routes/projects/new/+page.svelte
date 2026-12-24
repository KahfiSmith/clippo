<script lang="ts">
  import { goto } from '$app/navigation';
  import { api, errorMessage } from '$lib/api/client';

  let name = $state('');
  let busy = $state(false);
  let error = $state('');

  async function create(event: SubmitEvent) {
    event.preventDefault();
    if (!name.trim() || busy) return;
    busy = true;
    error = '';
    try {
      const project = await api.createProject(name);
      await goto(`/projects/${project.id}`);
    } catch (cause) {
      error = errorMessage(cause);
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head><title>New project · Clippo</title></svelte:head>

<a class="back-link" href="/">← Projects</a>
<div class="page-heading"><h1>New project</h1></div>
<form class="panel create-panel stack" onsubmit={create}>
  <label class="field">
    <span>Project name</span>
    <input bind:value={name} placeholder="e.g. Interview highlights" required maxlength="120" />
  </label>
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  <div class="actions">
    <a href="/" class="button">Cancel</a>
    <button class="button primary" disabled={busy || !name.trim()}>
      {busy ? 'Creating…' : 'Create project'}
    </button>
  </div>
</form>

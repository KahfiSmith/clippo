<script lang="ts">
  import { goto } from '$app/navigation';
  import { api, errorMessage } from '#lib/api/client.ts';

  let mode = $state<'file' | 'youtube'>('file');
  let url = $state('');
  let name = $state('');
  let busy = $state(false);
  let error = $state('');
  const isYouTube = $derived(mode === 'youtube');

  async function create(event: SubmitEvent) {
    event.preventDefault();
    if ((isYouTube ? !url.trim() : !name.trim()) || busy) return;
    busy = true;
    error = '';
    try {
      const project = isYouTube
        ? await api.createYouTubeProject(url.trim(), name.trim())
        : await api.createProject(name);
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
    <span>Video source</span>
    <select bind:value={mode} disabled={busy}>
      <option value="file">Local MP4</option>
      <option value="youtube">YouTube link</option>
    </select>
  </label>
  {#if isYouTube}
    <label class="field">
      <span>YouTube URL</span>
      <input type="url" bind:value={url} placeholder="https://www.youtube.com/watch?v=…" required maxlength="500" disabled={busy} />
    </label>
    <p class="field-help">Import a timed transcript after creating the project to find moments you can open on YouTube.</p>
  {/if}
  <label class="field">
    <span>{isYouTube ? 'Project name (optional)' : 'Project name'}</span>
    <input bind:value={name} placeholder="e.g. Interview highlights" required={!isYouTube} maxlength="120" disabled={busy} />
  </label>
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  <div class="actions">
    <a href="/" class="button">Cancel</a>
    <button class="button primary" disabled={busy || (isYouTube ? !url.trim() : !name.trim())}>
      {busy ? 'Creating…' : 'Create project'}
    </button>
  </div>
</form>

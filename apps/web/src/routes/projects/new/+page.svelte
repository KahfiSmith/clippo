<script lang="ts">
  import { goto } from '$app/navigation';
  import { api, errorMessage, send } from '#lib/api/client.ts';

  let reference = $state('');
  let capabilities = $state<{ video_id: string; title?: string; metadata: string; replay: string; media: string; captions: string }>();
  let referenceError = $state('');
  async function inspect(event: SubmitEvent) {
    event.preventDefault();
    referenceError = '';
    try { capabilities = await send('POST', '/references/youtube', {url:reference}); }
    catch (cause) { referenceError = errorMessage(cause); }
  }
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

<details class="panel reference">
  <summary>Check a YouTube reference</summary>
  <form class="stack" onsubmit={inspect}>
    <label class="field"><span>YouTube URL</span><input type="url" required bind:value={reference} /></label>
    <button class="button">Check capabilities</button>
  </form>
  {#if referenceError}<p class="notice error" role="alert">{referenceError}</p>{/if}
  {#if capabilities}
    <p><strong>{capabilities.title ?? capabilities.video_id}</strong></p>
    <p class="muted">{capabilities.metadata} {capabilities.media} {capabilities.captions} {capabilities.replay}</p>
  {/if}
</details>
<style>.reference { margin-top: 1rem; max-width: 37rem; } .reference form { margin-top: .65rem; }</style>

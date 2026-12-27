<script lang="ts">
  import ExportPreview from '#lib/ExportPreview.svelte';
  import JobProgress from '#lib/JobProgress.svelte';
  import { onMount } from 'svelte';
  import { api, errorMessage, request, send, type Job } from '#lib/api/client.ts';
  import { jobLabel } from '#lib/format.ts';
  import type { components } from '#lib/api/schema.d.ts';

  let exports = $state<components['schemas']['ExportView'][]>([]);
  let jobs = $state<Job[]>([]);
  let busy = $state('');
  let error = $state('');
  const other = $derived(jobs.filter((job) => !exports.some((entry) => entry.job.id === job.id)
    && ['queued','running','cancel_requested','failed'].includes(job.state)));

  async function refresh() {
    try { [exports, jobs] = await Promise.all([request<typeof exports>('/exports'), request<Job[]>('/jobs')]); }
    catch (cause) { error = errorMessage(cause); }
  }
  onMount(() => {
    void refresh();
    const stream = new EventSource('/api/v1/jobs/events');
    stream.addEventListener('jobs', refresh);
    const timer = setInterval(() => { if (stream.readyState !== EventSource.OPEN) void refresh(); }, 2500);
    return () => { stream.close(); clearInterval(timer); };
  });
  async function act(id: string, action: 'retry' | 'cancel') {
    busy = id; error = '';
    try { await send('POST', `/jobs/${id}/${action}`, {}); await refresh(); }
    catch (cause) { error = errorMessage(cause); } finally { busy = ''; }
  }
</script>

<svelte:head><title>Exports · Clippo</title></svelte:head>
<div class="page-heading"><h1>Exports</h1></div>
{#if error}<p class="notice error" role="alert">{error}</p>{/if}
{#if !exports.length}<p class="muted">Exports will appear here after you queue a clip.</p>{/if}
{#if exports.length}
  <section class="panel stack">
    {#each exports as item (item.id)}
      <div class="export-item">
        <div class="section-header">
          <div><strong>{item.name}</strong><small>Revision {item.revision} · {jobLabel(item.job)}</small>
            {#if item.job.error}<small class="export-error">{item.job.error}</small>{/if}
            <JobProgress job={item.job} label={`Export progress for ${item.name}`} />
          </div>
          <div class="actions">
            {#if item.subtitles_editable}
              <a class="button compact" href="/exports/{item.id}/subtitles">Edit subtitles</a>
            {/if}
            {#if item.asset_id}<a class="button compact" href={api.asset(item.asset_id, true)} download>Download MP4</a>{/if}
            {#if ['queued','running'].includes(item.job.state)}
              <button class="button compact" disabled={!!busy} onclick={() => act(item.job.id, 'cancel')}>Cancel</button>
            {:else if ['failed','cancelled'].includes(item.job.state)}
              <button class="button compact" disabled={!!busy} onclick={() => act(item.job.id, 'retry')}>Retry</button>
            {/if}
          </div>
        </div>
        {#if item.asset_id}<ExportPreview assetId={item.asset_id} name={item.name} />{/if}
      </div>
    {/each}
  </section>
{/if}
{#if other.length}
  <section class="panel stack other">
    <h2>Other processing jobs</h2>
    {#each other as job (job.id)}
      <div class="section-header">
        <div><span>{jobLabel(job)}</span>{#if job.error}<small>{job.error}</small>{/if}<JobProgress {job} label="Processing progress" /></div>
        {#if ['queued','running'].includes(job.state)}
          <button class="button compact" disabled={!!busy} onclick={() => act(job.id, 'cancel')}>Cancel job</button>
        {:else if job.state === 'failed'}
          <button class="button compact" disabled={!!busy} onclick={() => act(job.id, 'retry')}>Retry job</button>
        {/if}
      </div>
    {/each}
  </section>
{/if}
<style>
  .export-item { display: grid; gap: .5rem; }
  .other { margin-top: .9rem; }
</style>

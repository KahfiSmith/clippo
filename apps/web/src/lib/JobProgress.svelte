<script lang="ts">
  import type { Job } from './api/client';
  let { job, label }: { job: Job; label: string } = $props();
</script>

{#if job.progress_percent != null && ['running', 'succeeded', 'cancel_requested'].includes(job.state)}
  <div class="meter">
    <progress value={job.progress_percent} max="100" aria-label={label}></progress>
    <span class="mono muted">{job.progress_percent}%</span>
  </div>
{/if}

<style>
  .meter { display: flex; align-items: center; gap: .4rem; font-size: .76rem; }
  progress { accent-color: var(--accent); width: min(9rem, 30vw); height: .42rem; }
</style>

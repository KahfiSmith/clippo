<script lang="ts">
  import { ApiError, errorMessage, send, type Job } from './api/client';

  let { job, label, onRequest, onChanged }: {
    job: Job;
    label: string;
    onRequest?: () => void;
    onChanged?: () => Promise<void>;
  } = $props();

  let busy = $state(false);
  let error = $state('');
  const cancellable = $derived(job.state === 'queued' || job.state === 'running');

  async function cancel() {
    if (!cancellable || busy) return;
    busy = true;
    error = '';
    try {
      onRequest?.();
      try { await send<Job>('POST', `/jobs/${job.id}/cancel`, {}); }
      catch (cause) {
        if (!(cause instanceof ApiError && cause.code === 'job_finished')) throw cause;
      }
      await onChanged?.();
    } catch (cause) {
      error = errorMessage(cause);
    } finally {
      busy = false;
    }
  }
</script>

{#if cancellable}
  <button class="button compact cancel-job" type="button" aria-label={label} title={label}
    disabled={busy} onclick={cancel}><span aria-hidden="true">×</span></button>
  {#if error}<small class="export-error" role="alert">{error}</small>{/if}
{/if}

<style>
  .button.cancel-job { min-inline-size: 2rem; font-size: 1.15rem; line-height: 1; }
</style>

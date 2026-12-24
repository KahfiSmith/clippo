<script lang="ts">
  import { onMount } from 'svelte';
  import { request } from './api/client';
  import type { components } from './api/schema';

  let online = $state<boolean>();
  onMount(() => {
    let active = true;
    let polling = false;
    async function update() {
      if (polling) return;
      polling = true;
      try {
        const state = await request<components['schemas']['WorkerStatus']>('/worker/status');
        if (active) online = state.online;
      } catch {
        // An unreachable API is reported by the active page rather than guessed here.
        if (active) online = undefined;
      } finally { polling = false; }
    }
    void update();
    const timer = setInterval(update, 3000);
    return () => { active = false; clearInterval(timer); };
  });
</script>

{#if online === false}
  <p class="notice" role="status"><strong>Worker offline.</strong> Queued work will resume when the local worker starts.</p>
{/if}

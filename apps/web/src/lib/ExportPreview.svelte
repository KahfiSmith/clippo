<script lang="ts">
  import { api } from './api/client';

  let { assetId, name }: { assetId: string; name: string } = $props();
  let open = $state(false);
</script>

<details bind:open>
  <summary>Preview clip</summary>
  {#if open}
    <!-- The rendered MP4 may already have burned-in captions. -->
    <!-- svelte-ignore a11y_media_has_caption -->
    <video controls playsinline preload="metadata" aria-label={name} src={api.asset(assetId)}></video>
  {/if}
</details>

<style>
  video {
    display: block;
    max-inline-size: 100%;
    max-block-size: 65vh;
    margin-block-start: .55rem;
  }
</style>

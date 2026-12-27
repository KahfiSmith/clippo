<script lang="ts">
  import type { components } from './api/schema';

  let { item }: { item: Pick<components['schemas']['ExportView'], 'id' | 'subtitles_editable'> } = $props();
</script>

{#if item.subtitles_editable}
  <a class="button compact" href="/exports/{item.id}/subtitles">Edit subtitles</a>
{/if}

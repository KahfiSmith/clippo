<script lang="ts">
  import './app.css';
  import { page } from '$app/state';
  import WorkerIndicator from '#lib/WorkerIndicator.svelte';
  let { children } = $props();
</script>

<svelte:head>
  <meta name="theme-color" content="#101116" />
  <meta name="description" content="Import, trim and export videos locally with Clippo." />
</svelte:head>

<header class="app-header">
  <div class="header-inner">
    <a class="brand" href="/" aria-label="Clippo home">
      <span class="brand-mark" aria-hidden="true"><span></span></span>
      Clippo<span class="brand-period" aria-hidden="true">.</span>
    </a>
    <nav aria-label="Main"><a href="/" aria-current={['/', '/projects/new'].includes(page.url.pathname) ? 'page' : undefined}>Clipper</a><a href="/projects" aria-current={(/^(?:\/projects(?:\/(?!new$)[^/]+)?|\/editor\/[^/]+)$/.test(page.url.pathname)) ? 'page' : undefined}>Projects</a><a href="/templates">Templates</a><a href="/exports">Exports</a><a href="/settings">Settings</a></nav>
  </div>
</header>
<main class="app-main">
  <WorkerIndicator />
  {@render children()}
</main>

<style>
  nav { display: flex; gap: 1rem; flex-wrap: wrap; }
  nav a[aria-current="page"] { font-weight: 750; color: #f2f1f6; }
  @media (max-width: 480px) {
    .header-inner { flex-wrap: wrap; min-height: auto; gap: .45rem .85rem; padding-block: .65rem; }
    nav { flex-wrap: wrap; gap: .45rem .65rem; }
  }
</style>

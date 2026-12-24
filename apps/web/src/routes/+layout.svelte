<script lang="ts">
  import './app.css';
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
    <nav aria-label="Main"><a href="/">Projects</a></nav>
  </div>
</header>
<main class="app-main">
  {@render children()}
</main>

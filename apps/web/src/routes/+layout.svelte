<script lang="ts">
  import { page } from '$app/state';
  import './app.css';
  import WorkerIndicator from '#lib/WorkerIndicator.svelte';
  let { children } = $props();
  const links = [
    { href: '/', label: 'Projects', sections: ['projects', 'editor'] },
    { href: '/templates', label: 'Templates', sections: ['templates'] },
    { href: '/exports', label: 'Exports', sections: ['exports'] },
    { href: '/settings', label: 'Settings', sections: ['settings'] }
  ];
  const path = $derived(page.url.pathname.replace(/\/+$/, '') || '/');
  const section = $derived(path.split('/')[1]);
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
    <nav aria-label="Main">
      {#each links as link (link.href)}
        <a href={link.href}
          aria-current={path === link.href ? 'page' : link.sections.includes(section) ? 'location' : undefined}>
          {link.label}
        </a>
      {/each}
    </nav>
  </div>
</header>
<main class="app-main">
  <WorkerIndicator />
  {@render children()}
</main>

<style>
  nav { display: flex; gap: 1rem; }
  nav a[aria-current] { font-weight: 700; }
</style>

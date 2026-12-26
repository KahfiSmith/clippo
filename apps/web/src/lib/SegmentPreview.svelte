<script lang="ts">
  import { onMount } from 'svelte';
  import { timecode, youtubeEmbedUrl, YOUTUBE_EMBED_ORIGIN } from './format';

  let { startMs, endMs, proxyUrl, watchUrl }: {
    startMs: number;
    endMs: number;
    proxyUrl?: string;
    watchUrl?: string;
  } = $props();

  const id = $props.id();
  const duration = $derived(endMs - startMs);
  let iframe = $state<HTMLIFrameElement>();
  let video = $state<HTMLVideoElement>();
  let embedUrl = $state<string | null>(null);
  let ready = $state(false);
  let playing = $state(false);
  let finished = $state(false);
  let muted = $state(false);
  let elapsed = $state(0);
  let error = $state('');
  let hasStarted = false;
  let frame = 0;
  let awaitingStart = false;

  // Keep the YouTube widget isolated in its iframe. Only that window can report playback.
  type Command = 'addEventListener' | 'loadVideoById' | 'playVideo' | 'pauseVideo' | 'mute' | 'unMute';
  function send(message: { event: 'listening' } | { event: 'command'; func: Command; args: unknown[] }) {
    iframe?.contentWindow?.postMessage(JSON.stringify({ ...message, id, channel: 'widget' }), YOUTUBE_EMBED_ORIGIN);
  }

  function command(func: Command, ...args: unknown[]) {
    send({ event: 'command', func, args });
  }

  function pause() {
    if (video) video.pause();
    else command('pauseVideo');
    playing = false;
  }

  function finish() {
    pause();
    finished = true;
    elapsed = duration;
    if (video) video.currentTime = endMs / 1000;
  }

  function updatePosition(seconds: number) {
    if (!Number.isFinite(seconds)) return;
    const position = Math.round(seconds * 1000);
    // A late update from the previous run can arrive while YouTube is loading a replay.
    if (awaitingStart && position >= endMs) return;
    awaitingStart = false;
    if (position >= endMs) {
      if (!finished || playing) finish();
    } else {
      elapsed = Math.max(0, position - startMs);
    }
  }

  function handleYouTube(event: MessageEvent) {
    if (event.origin !== YOUTUBE_EMBED_ORIGIN || event.source !== iframe?.contentWindow || typeof event.data !== 'string') return;
    let message;
    try {
      message = JSON.parse(event.data);
    } catch {
      return;
    }
    if (message?.id !== id) return;
    if (message.event === 'readyToListen') {
      send({ event: 'listening' });
    } else if (message.event === 'onError') {
      error = 'YouTube could not play this preview.';
      ready = false;
    } else if (message.event === 'initialDelivery' || message.event === 'infoDelivery') {
      if (!ready && message.event !== 'initialDelivery') return;
      if (!ready) {
        ready = true;
        error = '';
        command('addEventListener', 'onError');
      }
      const state = message.info?.playerState;
      if (typeof state === 'number') {
        playing = state === 1;
        if (playing) hasStarted = true;
      }
      if (hasStarted && typeof message.info?.currentTime === 'number') updatePosition(message.info.currentTime);
      if (state === 0 && hasStarted && !awaitingStart) {
        finished = true;
        playing = false;
      }
    }
  }

  onMount(() => {
    if (proxyUrl || !watchUrl) return;
    embedUrl = youtubeEmbedUrl(watchUrl, startMs, endMs, window.location.origin);
    if (!embedUrl) {
      error = 'This YouTube link could not be previewed.';
      return;
    }
    window.addEventListener('message', handleYouTube);
    const handshake = window.setInterval(() => {
      if (ready || error) window.clearInterval(handshake);
      else send({ event: 'listening' });
    }, 250);
    const timeout = window.setTimeout(() => {
      if (!ready && !error) error = 'YouTube did not load the preview. Close it and try again.';
    }, 12_000);
    return () => {
      window.removeEventListener('message', handleYouTube);
      window.clearInterval(handshake);
      window.clearTimeout(timeout);
    };
  });

  function loadLocal() {
    if (!video) return;
    if (startMs < 0 || endMs > video.duration * 1000 + 100) {
      error = 'This range is outside the available local preview.';
      return;
    }
    video.currentTime = startMs / 1000;
    ready = true;
  }

  function trackLocal() {
    if (!video) return;
    updatePosition(video.currentTime);
    if (!video.paused) frame = requestAnimationFrame(trackLocal);
  }

  function play() {
    if (playing) {
      pause();
      return;
    }
    const restart = finished || !hasStarted;
    if (restart) {
      finished = false;
      elapsed = 0;
    }
    hasStarted = true;
    if (video) {
      if (restart) video.currentTime = startMs / 1000;
      void video.play().catch(() => { error = 'The local preview could not play.'; });
    } else if (restart && embedUrl) {
      awaitingStart = true;
      command('loadVideoById', {
        videoId: new URL(embedUrl).pathname.split('/').at(-1),
        startSeconds: startMs / 1000,
        endSeconds: endMs / 1000
      });
    } else {
      command('playVideo');
    }
  }

  function toggleMute() {
    muted = !muted;
    if (video) video.muted = muted;
    else command(muted ? 'mute' : 'unMute');
  }

  $effect(() => () => cancelAnimationFrame(frame));
</script>

{#if proxyUrl}
  <!-- svelte-ignore a11y_media_has_caption -->
  <video bind:this={video} src={proxyUrl} preload="metadata" playsinline
    onloadedmetadata={loadLocal} onerror={() => { error = 'The local preview could not load.'; ready = false; }}
    onplay={() => { playing = true; trackLocal(); }}
    onpause={() => { playing = false; cancelAnimationFrame(frame); }}
    onended={() => { playing = false; finished = true; }}></video>
{:else if embedUrl}
  <iframe bind:this={iframe} src={embedUrl} title="YouTube segment"
    allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen
    referrerpolicy="strict-origin-when-cross-origin" onload={() => send({ event: 'listening' })}></iframe>
{/if}

<div class="segment-controls">
  <button type="button" class="button compact" onclick={play} disabled={!ready}>
    {playing ? 'Pause segment' : finished ? 'Replay segment' : 'Play segment'}
  </button>
  <button type="button" class="button compact" onclick={toggleMute} disabled={!ready} aria-pressed={muted}>Mute</button>
  <progress aria-label="Segment playback" max={duration} value={elapsed}></progress>
  <span class="mono">{timecode(elapsed)} / {timecode(duration)}</span>
</div>
{#if error}<p class="notice error" role="alert">{error}</p>{/if}

<style>
  video, iframe {
    display: block; inline-size: 100%; aspect-ratio: 16 / 9;
    border: 0; border-radius: .45rem; background: #000;
  }
  .segment-controls { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin-block-start: .5rem; }
  progress { flex: 1 1 6rem; min-inline-size: 0; accent-color: var(--accent); }
</style>

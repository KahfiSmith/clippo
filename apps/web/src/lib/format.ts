import type { Job } from './api/client';

export function timecode(ms: number) {
  const totalSeconds = Math.floor(ms / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = String(Math.floor(totalSeconds / 60) % 60).padStart(2, '0');
  const seconds = String(totalSeconds % 60).padStart(2, '0');
  return `${hours ? `${hours}:` : ''}${minutes}:${seconds}.${String(ms % 1000).padStart(3, '0')}`;
}

const stages: Record<string, string> = {
  queued: 'Queued',
  starting: 'Starting',
  probing: 'Checking video',
  checking_source: 'Checking original',
  creating_proxy: 'Creating preview',
  downloading: 'Downloading segment',
  tracking: 'Tracking speaker',
  encoding: 'Encoding',
  verifying: 'Verifying',
  ready: 'Ready',
  transcribing: 'Transcribing',
  cancel_requested: 'Cancelling',
  cancelled: 'Cancelled',
  failed: 'Failed'
};

export const jobLabel = (job: Job) => stages[job.stage] ?? job.state;

export function youtubeTimestamp(watchUrl: string, ms: number): string {
  const url = new URL(watchUrl);
  url.searchParams.set('t', `${Math.floor(ms / 1000)}s`);
  return url.href;
}

export const YOUTUBE_EMBED_ORIGIN = 'https://www.youtube-nocookie.com';

export function youtubeEmbedUrl(watchUrl: string, startMs: number, endMs: number, origin: string): string | null {
  try {
    const id = new URL(watchUrl).searchParams.get('v') ?? '';
    if (!/^[A-Za-z0-9_-]{11}$/.test(id)) return null;
    const start = Math.max(0, Math.floor(startMs / 1000));
    const end = Math.max(start + 1, Math.ceil(endMs / 1000));
    const params = new URLSearchParams({
      start: String(start),
      end: String(end),
      controls: '0',
      disablekb: '1',
      playsinline: '1',
      enablejsapi: '1',
      origin,
      rel: '0'
    });
    return `${YOUTUBE_EMBED_ORIGIN}/embed/${encodeURIComponent(id)}?${params}`;
  } catch {
    return null;
  }
}

/**
 * Parse a manual timestamp string into seconds.
 * Supports:
 * - Colon formats: MM:SS, H:MM:SS, with optional fractional seconds (e.g. "23:48", "1:02:30.5")
 * - Decimal seconds: e.g. "1.5", "0.5"
 * - Compact digits: 1–2 digits = seconds ("45"), 3 = M:SS ("125" -> 85s),
 *   4 = MM:SS ("2348" -> 1428s), 5–6 = H:MM:SS ("10230" -> 3750s).
 */
export function parseTimestamp(raw: string): number | null {
  const value = raw.trim();
  if (!value) return null;

  if (value.includes(':')) {
    const parts = value.split(':');
    if (parts.length !== 2 && parts.length !== 3) return null;
    const last = parts[parts.length - 1];
    const head = parts.slice(0, -1);
    if (!/^\d{1,2}(?:\.\d{1,3})?$/.test(last)) return null;
    if (!head.every((part) => /^\d{1,2}$/.test(part))) return null;
    const seconds = Number(last);
    if (seconds >= 60) return null;
    if (head.length === 1) {
      const minutes = Number(head[0]);
      return Math.round((minutes * 60 + seconds) * 1000) / 1000;
    }
    const hours = Number(head[0]);
    const minutes = Number(head[1]);
    if (minutes >= 60) return null;
    return Math.round((hours * 3600 + minutes * 60 + seconds) * 1000) / 1000;
  }

  if (/^\d+(?:\.\d{1,3})?$/.test(value)) {
    if (value.includes('.') || value.length <= 2) {
      const seconds = Number(value);
      return Number.isFinite(seconds) ? Math.round(seconds * 1000) / 1000 : null;
    }
    if (value.length > 6) return null;
    const seconds = Number(value.slice(-2));
    if (seconds >= 60) return null;
    if (value.length <= 4) {
      const minutes = Number(value.slice(0, -2));
      return minutes * 60 + seconds;
    }
    const minutes = Number(value.slice(-4, -2));
    const hours = Number(value.slice(0, -4));
    if (minutes >= 60) return null;
    return hours * 3600 + minutes * 60 + seconds;
  }

  return null;
}

/** Format seconds back into a readable input string (keeping <60s compact). */
export function formatTimestampInput(seconds: number): string {
  const totalMs = Math.max(0, Math.round(seconds * 1000));
  const wholeSeconds = Math.floor(totalMs / 1000);
  const ms = totalMs % 1000;
  const fraction = ms ? `.${String(ms).padStart(3, '0').replace(/0+$/, '')}` : '';
  if (wholeSeconds < 60) return `${wholeSeconds}${fraction}`;
  const hours = Math.floor(wholeSeconds / 3600);
  const minutes = Math.floor((wholeSeconds % 3600) / 60);
  const secs = String(wholeSeconds % 60).padStart(2, '0');
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, '0')}:${secs}${fraction}`;
  return `${minutes}:${secs}${fraction}`;
}

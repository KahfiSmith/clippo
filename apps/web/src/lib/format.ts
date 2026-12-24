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

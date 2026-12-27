import type { components } from './schema';

type Schema = components['schemas'];
export type Project = Schema['ProjectSummary'];
export type ProjectDetail = Schema['ProjectView'];
export type Clip = Schema['ClipView'];
export type Trim = Schema['TrimInput'];
export type Job = Schema['JobView'];
export type Transcript = Schema['TranscriptView'];
export type TranscriptFormat = Transcript['format'];
export type TranscriptSegment = Schema['TranscriptSegmentView'];
export type TranscriptWord = Schema['TranscriptWordView'];

const prefix = '/api/v1';
let nonce: string | undefined;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly code?: string,
    readonly fields: { location: (string | number)[]; message: string }[] = []
  ) {
    super(message);
  }
}

export async function requestRaw(path: string, init: RequestInit = {}): Promise<Response> {
  const method = init.method ?? 'GET';
  const mutation = method !== 'GET';
  const headers = new Headers(init.headers);
  if (mutation) {
    nonce ??= (await request<Schema['SessionView']>('/session')).nonce;
    headers.set('X-Clippo-Nonce', nonce);
  }

  let response: Response;
  try {
    response = await fetch(prefix + path, { ...init, headers });
  } catch {
    throw new ApiError('Clippo could not reach the local server.');
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    if (mutation && error?.code === 'invalid_session') nonce = undefined;
    throw new ApiError(error?.message ?? 'The request could not be completed.', error?.code, error?.details?.fields);
  }
  return response;
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  return (await requestRaw(path, init)).json() as Promise<T>;
}

export function send<T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body: object) {
  return request<T>(path, {
    method,
    body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json' }
  });
}

export const api = {
  projects: () => request<Project[]>('/projects'),
  createProject: (name: string) => send<Project>('POST', '/projects', { name }),
  createYouTubeProject: (url: string, name: string) =>
    send<Project>('POST', '/projects/youtube', { url, name: name || null }),
  project: (id: string) => request<ProjectDetail>(`/projects/${id}`),
  upload: (projectId: string, file: File) =>
    request<Schema['ImportReceipt']>(
      `/projects/${projectId}/sources/upload?filename=${encodeURIComponent(file.name)}`,
      { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } }
    ),
  transcripts: (sourceId: string, offset = 0) =>
    request<Schema['TranscriptPage']>(`/sources/${sourceId}/transcripts?offset=${offset}`),
  importTranscript: (sourceId: string, file: File, format: TranscriptFormat, language: string) => {
    const query = new URLSearchParams({ filename: file.name, format, language });
    return request<Transcript>(`/sources/${sourceId}/transcripts?${query}`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': 'application/octet-stream' }
    });
  },
  transcriptSegments: (id: string, offset = 0) =>
    request<Schema['TranscriptSegmentPage']>(`/transcripts/${id}/segments?offset=${offset}`),
  transcriptWords: (id: string, ordinal: number, offset = 0) =>
    request<Schema['TranscriptWordPage']>(
      `/transcripts/${id}/segments/${ordinal}/words?offset=${offset}`
    ),
  createClip: (sourceId: string, trim: Trim) =>
    send<Clip>('POST', `/sources/${sourceId}/clips`, trim),
  editClip: (clip: Clip, trim: Trim) =>
    send<Clip>('PUT', `/clips/${clip.id}/editor`, { ...trim, expected_revision: clip.revision }),
  exportClip: (clip: Clip) =>
    send<Schema['ExportView']>('POST', '/exports', {
      clip_id: clip.id,
      expected_revision: clip.revision
    }),
  uploadFont: (file: File) => request<Schema['LibraryView']>(
    `/library/fonts?filename=${encodeURIComponent(file.name)}`,
    { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file }
  ),
  asset: (id: string, download = false) =>
    `${prefix}/assets/${id}/content${download ? '?download=true' : ''}`
};

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong.';
}

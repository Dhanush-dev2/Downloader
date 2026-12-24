/**
 * Typed fetch wrapper for the MediaFetch API.
 *
 * Every failing endpoint answers with the same envelope, so failures are
 * normalised into a single `ApiError` carrying the documented error code.
 */

import type {
  AnalyzeResponse,
  ApiErrorBody,
  DownloadCreateResponse,
  DownloadRequest,
  HealthResponse,
  HistoryResponse,
  JobStatusResponse,
  PlaylistCreateResponse,
  PlaylistDownloadRequest,
  PlaylistStatusResponse,
  SettingsResponse,
  SettingsUpdate,
  TorrentCreateResponse,
  TorrentDownloadRequest,
  TorrentMetadataResponse,
  TorrentStatusResponse,
} from '../types';

const RAW_BASE = import.meta.env.VITE_API_BASE ?? '/api';
export const API_BASE = String(RAW_BASE).replace(/\/+$/, '');

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly retryAfter: number | undefined;
  readonly requestId: string | undefined;

  constructor(
    message: string,
    code: string,
    status: number,
    options: { retryAfter?: number; requestId?: string } = {},
  ) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.retryAfter = options.retryAfter;
    this.requestId = options.requestId;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set('Accept', 'application/json');
  // Multipart bodies must keep the browser-generated boundary, so only JSON
  // bodies get an explicit Content-Type.
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(
      'Cannot reach the MediaFetch API. Is the backend running on port 8000?',
      'NETWORK_ERROR',
      0,
    );
  }

  const raw = await response.text();
  let payload: unknown = null;
  if (raw) {
    try {
      payload = JSON.parse(raw);
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    const body = (payload ?? {}) as Partial<ApiErrorBody>;
    throw new ApiError(
      body.message ?? `Request failed with status ${response.status}.`,
      body.error_code ?? 'SERVER_ERROR',
      response.status,
      { retryAfter: body.retry_after, requestId: body.request_id },
    );
  }

  if (payload === null) {
    throw new ApiError('The API returned an empty response.', 'SERVER_ERROR', response.status);
  }

  return payload as T;
}

export const api = {
  health: (signal?: AbortSignal) => request<HealthResponse>('/health', { signal }),

  analyze: (url: string, signal?: AbortSignal) =>
    request<AnalyzeResponse>('/analyze', {
      method: 'POST',
      body: JSON.stringify({ url }),
      signal,
    }),

  startDownload: (payload: DownloadRequest) =>
    request<DownloadCreateResponse>('/download', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  jobStatus: (id: string, signal?: AbortSignal) =>
    request<JobStatusResponse>(`/download/${encodeURIComponent(id)}/status`, { signal }),

  cancelJob: (id: string) =>
    request<JobStatusResponse>(`/download/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  startPlaylist: (payload: PlaylistDownloadRequest) =>
    request<PlaylistCreateResponse>('/playlist/download', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  playlistStatus: (id: string, signal?: AbortSignal) =>
    request<PlaylistStatusResponse>(`/playlist/${encodeURIComponent(id)}/status`, { signal }),

  cancelPlaylist: (id: string) =>
    request<PlaylistStatusResponse>(`/playlist/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  /** Direct URL for the browser to fetch as a file download. */
  fileUrl: (id: string) => `${API_BASE}/download/${encodeURIComponent(id)}/file`,

  // ---- torrents ---------------------------------------------------------
  torrentMetadata: (url: string, signal?: AbortSignal) =>
    request<TorrentMetadataResponse>('/torrent/metadata', {
      method: 'POST',
      body: JSON.stringify({ url }),
      signal,
    }),

  torrentMetadataFile: (file: File, signal?: AbortSignal) => {
    const body = new FormData();
    body.append('file', file);
    return request<TorrentMetadataResponse>('/torrent/metadata/file', {
      method: 'POST',
      body,
      signal,
    });
  },

  startTorrent: (payload: TorrentDownloadRequest) =>
    request<TorrentCreateResponse>('/torrent/download', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  startTorrentFile: (file: File, fileIndexes: number[]) => {
    const body = new FormData();
    body.append('file', file);
    body.append('file_indexes', fileIndexes.join(','));
    return request<TorrentCreateResponse>('/torrent/download/file', { method: 'POST', body });
  },

  torrentStatus: (id: string, signal?: AbortSignal) =>
    request<TorrentStatusResponse>(`/torrent/${encodeURIComponent(id)}/status`, { signal }),

  pauseTorrent: (id: string) =>
    request<TorrentStatusResponse>(`/torrent/${encodeURIComponent(id)}/pause`, { method: 'POST' }),

  resumeTorrent: (id: string) =>
    request<TorrentStatusResponse>(`/torrent/${encodeURIComponent(id)}/resume`, { method: 'POST' }),

  cancelTorrent: (id: string) =>
    request<TorrentStatusResponse>(`/torrent/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  /** Direct URL for one finished torrent file. */
  torrentFileUrl: (id: string, fileIndex: number) =>
    `${API_BASE}/torrent/${encodeURIComponent(id)}/files/${encodeURIComponent(String(fileIndex))}`,

  history: (signal?: AbortSignal) => request<HistoryResponse>('/downloads', { signal }),

  clearHistory: () => request<HistoryResponse>('/history', { method: 'DELETE' }),

  getSettings: (signal?: AbortSignal) => request<SettingsResponse>('/settings', { signal }),

  updateSettings: (patch: SettingsUpdate) =>
    request<SettingsResponse>('/settings', { method: 'PATCH', body: JSON.stringify(patch) }),
};

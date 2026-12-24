/**
 * Types mirroring the MediaFetch API contract.
 * Keep these in sync with `backend/app/models/schemas.py`.
 */

export type MediaKind = 'video' | 'audio';

/** What the analysed URL actually is. */
export type MediaTarget = 'single' | 'playlist';

export type JobStatus =
  | 'queued'
  | 'analyzing'
  | 'downloading'
  | 'processing'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'cancelled'
  | 'expired';

/** UI state machine for the home screen. */
export type UiState =
  | 'idle'
  | 'analyzing'
  | 'ready'
  | 'downloading'
  | 'processing'
  | 'completed'
  | 'failed';

export interface MediaFormat {
  format_id: string;
  label: string;
  kind: MediaKind;
  ext: string | null;
  resolution: string | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  vcodec: string | null;
  acodec: string | null;
  filesize: number | null;
  tbr: number | null;
  abr: number | null;
  vbr: number | null;
  has_video: boolean;
  has_audio: boolean;
  requires_merge: boolean;
  container: string | null;
  note: string | null;
  recommended: boolean;
}

export interface OutputOptions {
  video_containers: string[];
  audio_containers: string[];
  audio_bitrates: number[];
  ffmpeg_available: boolean;
  ffmpeg_hint: string | null;
}

export interface AnalyzeResponse {
  success: true;
  type: MediaTarget;
  url: string;
  source: string;
  title: string;
  thumbnail: string | null;
  duration: number | null;
  uploader: string | null;
  description: string | null;
  is_live: boolean;
  direct: boolean;
  webpage_url: string | null;
  formats: MediaFormat[];
  options: OutputOptions;
  warnings: string[];
  /** Populated only when `type === 'playlist'`. */
  entry_count: number;
  entries: PlaylistEntry[];
}

/** One analysed playlist track. Metadata only - nothing was downloaded. */
export interface PlaylistEntry {
  index: number;
  id: string | null;
  url: string;
  title: string;
  duration: number | null;
  thumbnail: string | null;
  uploader: string | null;
}

export interface PlaylistDownloadRequest {
  url: string;
  /** Explicit selection. Empty means "nothing selected". */
  entry_indexes: number[];
  /** Set only when the user asked for the entire playlist. */
  all_entries: boolean;
  media_type: MediaKind;
  output_format: string;
  audio_bitrate?: number | null;
  quality_label?: string | null;
  format_id?: string | null;
}

export interface PlaylistCreateResponse {
  success: true;
  playlist_id: string;
  status: JobStatus;
  title: string;
  entry_count: number;
  poll_url: string | null;
}

export interface PlaylistTrackStatus {
  index: number;
  download_id: string;
  title: string;
  status: JobStatus;
  progress: number;
  downloaded_bytes: number;
  total_bytes: number | null;
  filename: string | null;
  duration: number | null;
  downloadable: boolean;
  error: string | null;
  error_code: string | null;
}

export interface PlaylistStatusResponse {
  success: true;
  playlist_id: string;
  status: JobStatus;
  title: string;
  source: string | null;
  thumbnail: string | null;
  media_type: MediaKind | null;
  output_format: string | null;
  quality_label: string | null;
  progress: number;
  total_count: number;
  completed_count: number;
  failed_count: number;
  cancelled_count: number;
  active_count: number;
  current_index: number | null;
  current_title: string | null;
  current_progress: number;
  tracks: PlaylistTrackStatus[];
  error: string | null;
  error_code: string | null;
  created_at: string;
  completed_at: string | null;
  expires_at: string | null;
}

export interface DownloadRequest {
  url: string;
  format_id: string;
  media_type: MediaKind;
  output_format: string;
  audio_bitrate?: number | null;
  quality_label?: string | null;
}

export interface DownloadCreateResponse {
  success: true;
  download_id: string;
  status: JobStatus;
  filename: string | null;
  poll_url: string | null;
}

export interface JobStatusResponse {
  success: true;
  download_id: string;
  status: JobStatus;
  progress: number;
  speed: string | null;
  speed_bytes: number | null;
  eta: number | null;
  downloaded_bytes: number;
  total_bytes: number | null;
  filename: string | null;
  title: string;
  source: string | null;
  media_type: MediaKind | null;
  output_format: string | null;
  quality_label: string | null;
  thumbnail: string | null;
  duration: number | null;
  error: string | null;
  error_code: string | null;
  created_at: string;
  completed_at: string | null;
  expires_at: string | null;
}

/** Lifecycle states a torrent job reports (a subset of `JobStatus`). */
export type TorrentStatus =
  | 'queued'
  | 'analyzing'
  | 'downloading'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'expired';

/** `POST /api/torrent/metadata` body (magnet link). */
export interface TorrentMetadataRequest {
  url: string;
}

/** One selectable file advertised by a torrent's metadata. */
export interface TorrentFileOption {
  index: number;
  path: string;
  size: number;
  selectable: boolean;
}

/** Response of a torrent metadata probe. Nothing has been downloaded. */
export interface TorrentMetadataResponse {
  success: true;
  info_hash: string;
  name: string;
  total_size: number;
  file_count: number;
  files: TorrentFileOption[];
}

/** `POST /api/torrent/download` body (magnet link + explicit selection). */
export interface TorrentDownloadRequest {
  url: string;
  /** Explicit selection. Empty means "nothing selected" and is rejected. */
  file_indexes: number[];
}

export interface TorrentCreateResponse {
  success: true;
  download_id: string;
  status: TorrentStatus;
  info_hash: string | null;
  poll_url: string | null;
}

/** One file inside a tracked torrent job. */
export interface TorrentFileStatus {
  index: number;
  path: string;
  size: number;
  downloaded: number;
  selected: boolean;
}

export interface TorrentStatusResponse {
  success: true;
  download_id: string;
  status: TorrentStatus;
  download_type: 'torrent';
  info_hash: string;
  title: string;
  source: string | null;
  total_size: number;
  downloaded_bytes: number;
  progress: number;
  /** Bytes per second. */
  speed: number | null;
  eta: number | null;
  peers: number;
  seeds: number;
  upload_rate: number;
  download_rate: number;
  file_count: number;
  selected_count: number;
  files: TorrentFileStatus[];
  paused: boolean;
  downloadable: boolean;
  error: string | null;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  expires_at: string | null;
}

export interface HistoryItem {
  download_id: string;
  title: string;
  source: string | null;
  media_type: MediaKind | 'torrent' | null;
  output_format: string | null;
  quality_label: string | null;
  status: JobStatus;
  progress: number;
  filesize: number | null;
  created_at: string;
  completed_at: string | null;
  expires_at: string | null;
  downloadable: boolean;
  error: string | null;
}

export interface HistoryResponse {
  success: true;
  items: HistoryItem[];
  total: number;
}

export interface HealthResponse {
  api: boolean;
  yt_dlp: boolean;
  ffmpeg: boolean;
  version: string | null;
  yt_dlp_version: string | null;
  ffmpeg_version: string | null;
  download_dir: string | null;
  download_dir_writable: boolean;
  active_downloads: number;
  queued_downloads: number;
  max_concurrent_downloads: number;
  python_version: string | null;
  warnings: string[];
}

export interface SettingsResponse {
  success: true;
  app_name: string;
  download_dir: string;
  download_dir_is_default: boolean;
  temp_file_ttl: number;
  cleanup_interval_seconds: number;
  max_concurrent_downloads: number;
  rate_limit_per_minute: number;
  max_file_size: number;
  max_url_length: number;
  cors_origins: string[];
  ffmpeg_available: boolean;
  yt_dlp_available: boolean;
  preferred_video_format: string;
  preferred_audio_format: string;
  default_quality: string;
}

export interface SettingsUpdate {
  preferred_video_format?: string;
  preferred_audio_format?: string;
  default_quality?: string;
}

/** Standard error envelope returned by every failing endpoint. */
export interface ApiErrorBody {
  success: false;
  error_code: string;
  message: string;
  request_id?: string;
  retry_after?: number;
}

/** Human readable copy for each documented error code. */
export const ERROR_TITLES: Record<string, string> = {
  INVALID_URL: 'Invalid URL',
  BLOCKED_TARGET: 'Blocked address',
  UNSUPPORTED_SOURCE: 'Unsupported source',
  MEDIA_UNAVAILABLE: 'Media unavailable',
  PRIVATE_CONTENT: 'Restricted content',
  DRM_PROTECTED: 'DRM protected',
  FORMAT_UNAVAILABLE: 'Format unavailable',
  DOWNLOAD_FAILED: 'Download failed',
  PROCESSING_FAILED: 'Processing failed',
  FILE_EXPIRED: 'File expired',
  FILE_NOT_READY: 'Still working',
  RATE_LIMITED: 'Slow down',
  PLATFORM_RESTRICTED: 'Temporarily restricted',
  JOB_NOT_FOUND: 'Not found',
  NOT_FOUND: 'Not found',
  CANCELLED: 'Cancelled',
  FFMPEG_UNAVAILABLE: 'FFmpeg missing',
  TOO_LARGE: 'File too large',
  BUSY: 'Server busy',
  SERVER_ERROR: 'Server error',
  NETWORK_ERROR: 'Cannot reach the API',
};

export const ACTIVE_STATUSES: readonly JobStatus[] = [
  'queued',
  'analyzing',
  'downloading',
  'processing',
];

export const TERMINAL_STATUSES: readonly JobStatus[] = [
  'completed',
  'partial',
  'failed',
  'cancelled',
  'expired',
];

export function isActiveStatus(status: JobStatus): boolean {
  return ACTIVE_STATUSES.includes(status);
}

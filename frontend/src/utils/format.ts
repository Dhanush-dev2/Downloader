/** Presentation helpers. Kept dependency free and easily testable. */

const SIZE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const;

/** `153600000` -> `"146 MB"`. */
export function formatBytes(bytes: number | null | undefined, digits = 1): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return '—';
  if (bytes < 0) return '—';
  if (bytes === 0) return '0 B';

  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < SIZE_UNITS.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  const unit = SIZE_UNITS[unitIndex];
  if (unit === 'B') return `${Math.round(value)} B`;
  return `${value.toFixed(value >= 100 ? 0 : digits)} ${unit}`;
}

/** `5023000` -> `"4.8 MB/s"`. */
export function formatSpeed(bytesPerSecond: number | null | undefined): string {
  const size = formatBytes(bytesPerSecond);
  return size === '—' ? '—' : `${size}/s`;
}

/** `95` -> `"01:35"`, `3725` -> `"01:02:05"`. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return '—';
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (value: number) => String(value).padStart(2, '0');
  return hours > 0 ? `${pad(hours)}:${pad(minutes)}:${pad(secs)}` : `${pad(minutes)}:${pad(secs)}`;
}

/** Estimated time remaining, using the reported ETA or the measured speed. */
export function formatEta(
  eta: number | null | undefined,
  downloaded?: number | null,
  total?: number | null,
  speed?: number | null,
): string | null {
  if (typeof eta === 'number' && Number.isFinite(eta) && eta >= 0) {
    return formatDuration(eta);
  }
  if (total && downloaded != null && speed && speed > 0) {
    const remaining = Math.max(0, total - downloaded);
    return formatDuration(remaining / speed);
  }
  return null;
}

/** `"1.5"` -> `"1.5x"` realtime, or `null` when it cannot be computed. */
export function formatRatio(downloaded: number | null, total: number | null): number | null {
  if (!total || total <= 0 || downloaded === null) return null;
  return Math.min(100, (downloaded / total) * 100);
}

const RELATIVE = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });

/** `"Today"`, `"Yesterday"`, `"3 days ago"`, or a local date. */
export function formatRelativeDate(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';

  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const startOfDay = new Date(date);
  startOfDay.setHours(0, 0, 0, 0);
  const dayDiff = Math.round((startOfToday.getTime() - startOfDay.getTime()) / 86_400_000);

  if (dayDiff === 0) return 'Today';
  if (dayDiff === 1) return 'Yesterday';
  if (dayDiff > 1 && dayDiff < 7) return RELATIVE.format(-dayDiff, 'day');
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

/** `"14:32"`. */
export function formatTime(value: string | null | undefined): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

/** Compact codec label: `"avc1"` -> `"H.264"`. */
export function formatCodec(codec: string | null | undefined): string | null {
  if (!codec) return null;
  const key = codec.toLowerCase().split('.')[0];
  const names: Record<string, string> = {
    avc1: 'H.264',
    avc3: 'H.264',
    h264: 'H.264',
    hev1: 'H.265',
    hvc1: 'H.265',
    av01: 'AV1',
    vp8: 'VP8',
    vp9: 'VP9',
    av1: 'AV1',
    mp4a: 'AAC',
    aac: 'AAC',
    opus: 'Opus',
    vorbis: 'Vorbis',
    mp3: 'MP3',
    flac: 'FLAC',
    eac3: 'E-AC3',
    ac3: 'AC-3',
  };
  return names[key] ?? codec;
}

export function formatFps(fps: number | null | undefined): string | null {
  if (!fps) return null;
  return `${Number.isInteger(fps) ? fps : fps.toFixed(2)} FPS`;
}

export function formatResolution(
  resolution: string | null,
  height: number | null,
): string | null {
  if (resolution) return resolution;
  if (height) return `${height}p`;
  return null;
}

/** One-line description of a format, e.g. `"1080p MP4 · H.264 · 30 FPS · ~143 MB"`. */
export function describeFormat(parts: Array<string | null | undefined>): string {
  return parts.filter((part): part is string => Boolean(part)).join(' · ');
}

export function approximateSize(bytes: number | null | undefined): string {
  const formatted = formatBytes(bytes);
  return formatted === '—' ? '—' : `~${formatted}`;
}

/** Sentence case label for a job status, used in badges and toasts. */
export function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    queued: 'Queued',
    analyzing: 'Analyzing',
    downloading: 'Downloading',
    processing: 'Processing',
    completed: 'Completed',
    partial: 'Partially completed',
    failed: 'Failed',
    cancelled: 'Cancelled',
    expired: 'Expired',
  };
  return labels[status] ?? status;
}

export function truncate(value: string, max = 68): string {
  if (value.length <= max) return value;
  return `${value.slice(0, max - 1).trimEnd()}…`;
}

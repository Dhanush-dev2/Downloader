import type { JobStatus } from '../types';
import { formatBytes, formatEta, formatSpeed, statusLabel } from '../utils/format';

interface DownloadProgressProps {
  status: JobStatus;
  progress: number;
  speed: string | null;
  speedBytes: number | null;
  eta: number | null;
  downloadedBytes: number;
  totalBytes: number | null;
}

const PHASE_LABELS: Partial<Record<JobStatus, string>> = {
  queued: 'Waiting for a free slot',
  analyzing: 'Preparing the download',
  downloading: 'Transferring',
  processing: 'Merging and processing',
};

export function DownloadProgress({
  status,
  progress,
  speed,
  speedBytes,
  eta,
  downloadedBytes,
  totalBytes,
}: DownloadProgressProps) {
  const indeterminate = !totalBytes || totalBytes <= 0;
  const percentage = indeterminate ? null : Math.min(100, Math.max(0, progress));
  const etaText = formatEta(eta, downloadedBytes, totalBytes, speedBytes);
  const headline = PHASE_LABELS[status] ?? statusLabel(status);

  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-sm font-medium text-slate-200">{headline}</span>
        <span className="font-mono text-sm font-semibold text-white tabular-nums">
          {percentage === null ? '—' : `${percentage.toFixed(percentage < 10 ? 1 : 0)}%`}
        </span>
      </div>

      <div
        role="progressbar"
        aria-label="Download progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percentage === null ? undefined : Math.round(percentage)}
        aria-valuetext={
          percentage === null ? 'Total size unknown' : `${percentage.toFixed(1)} percent`
        }
        className="h-2.5 w-full overflow-hidden rounded-full bg-white/8"
      >
        <div
          className={[
            'h-full rounded-full bg-gradient-to-r from-brand-400 to-brand-600 transition-[width] duration-300 ease-out',
            percentage === null ? 'skeleton w-1/3' : '',
          ].join(' ')}
          style={percentage === null ? undefined : { width: `${percentage}%` }}
        />
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
        <span className="font-mono tabular-nums">
          {formatBytes(downloadedBytes)}
          {totalBytes ? ` / ${formatBytes(totalBytes)}` : ''}
        </span>
        {speed || speedBytes ? (
          <span className="font-mono tabular-nums">{speed ?? formatSpeed(speedBytes)}</span>
        ) : null}
        {etaText ? <span>ETA {etaText}</span> : null}
      </div>
    </div>
  );
}

export default DownloadProgress;

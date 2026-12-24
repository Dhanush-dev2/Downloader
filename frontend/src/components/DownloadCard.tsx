import {
  Ban,
  CheckCircle2,
  Clock3,
  Download,
  Film,
  Music,
  RotateCcw,
  X,
} from 'lucide-react';

import type { JobStatusResponse } from '../types';
import { isActiveStatus } from '../types';
import { formatBytes, statusLabel, truncate } from '../utils/format';
import { triggerFileDownload } from '../utils/download';
import DownloadProgress from './DownloadProgress';
import ErrorMessage from './ErrorMessage';

interface DownloadCardProps {
  job: JobStatusResponse;
  onCancel: (id: string) => void;
  onDismiss: (id: string) => void;
  onRetry?: (job: JobStatusResponse) => void;
  cancelling?: boolean;
}

export function DownloadCard({ job, onCancel, onDismiss, onRetry, cancelling = false }: DownloadCardProps) {
  const active = isActiveStatus(job.status);
  const TypeIcon = job.media_type === 'audio' ? Music : Film;
  const formatSummary = [job.quality_label, job.output_format?.toUpperCase()]
    .filter(Boolean)
    .join(' · ');

  const statusBadgeClasses: Record<string, string> = {
    completed: 'badge-success',
    failed: 'badge-danger',
    cancelled: 'badge',
    expired: 'badge',
  };
  const statusBadge = statusBadgeClasses[job.status] ?? 'badge-brand';

  return (
    <article className="glass-panel animate-fade-up overflow-hidden" aria-labelledby={`job-${job.download_id}`}>
      <div className="flex flex-col gap-4 p-5">
        <header className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3">
            <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
              <TypeIcon className="size-4 text-brand-300" aria-hidden />
            </span>
            <div className="min-w-0">
              <h3
                id={`job-${job.download_id}`}
                className="truncate text-sm font-semibold text-white"
                title={job.title}
              >
                {truncate(job.title, 62)}
              </h3>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-400">
                {formatSummary ? <span>{formatSummary}</span> : null}
                {job.source ? <span>· {job.source}</span> : null}
                {job.filename ? (
                  <span className="truncate font-mono text-[11px] text-slate-500" title={job.filename}>
                    {truncate(job.filename, 40)}
                  </span>
                ) : null}
              </p>
            </div>
          </div>

          <span className={`${statusBadge} shrink-0 normal-case`}>
            {job.status === 'completed' ? <CheckCircle2 className="size-3" aria-hidden /> : null}
            {job.status === 'processing' ? <Clock3 className="size-3" aria-hidden /> : null}
            {job.status === 'cancelled' ? <Ban className="size-3" aria-hidden /> : null}
            {statusLabel(job.status)}
          </span>
        </header>

        {active ? (
          <>
            <DownloadProgress
              status={job.status}
              progress={job.progress}
              speed={job.speed}
              speedBytes={job.speed_bytes}
              eta={job.eta}
              downloadedBytes={job.downloaded_bytes}
              totalBytes={job.total_bytes}
            />
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => onCancel(job.download_id)}
                disabled={cancelling || job.status === 'cancelled'}
                className="btn-danger px-3.5! py-2! text-xs!"
              >
                <X className="size-3.5" aria-hidden />
                {cancelling ? 'Cancelling…' : 'Cancel'}
              </button>
              <span className="text-xs text-slate-500">
                Partial files are deleted when a download is cancelled.
              </span>
            </div>
          </>
        ) : null}

        {job.status === 'completed' ? (
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-slate-400">
              {job.total_bytes ? formatBytes(job.total_bytes) : 'Ready to save'} · its temporary copy
              is removed automatically after the retention window.
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => triggerFileDownload(job.download_id)}
                className="btn-primary py-2!"
              >
                <Download className="size-4" aria-hidden />
                Download File
              </button>
              <button type="button" onClick={() => onDismiss(job.download_id)} className="btn-ghost py-2!">
                Dismiss
              </button>
            </div>
          </div>
        ) : null}

        {job.status === 'failed' ? (
          <div className="space-y-3">
            <ErrorMessage
              code={job.error_code}
              message={job.error ?? 'The download failed.'}
              onRetry={onRetry ? () => onRetry(job) : undefined}
              retryLabel="Retry download"
            />
            <button type="button" onClick={() => onDismiss(job.download_id)} className="btn-ghost py-1.5! text-xs!">
              Dismiss
            </button>
          </div>
        ) : null}

        {job.status === 'cancelled' || job.status === 'expired' ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-slate-400">
              {job.status === 'cancelled'
                ? 'This download was cancelled and its partial files were removed.'
                : 'The temporary file expired. Start the download again to get a fresh copy.'}
            </p>
            <div className="flex gap-2">
              {onRetry ? (
                <button
                  type="button"
                  onClick={() => onRetry(job)}
                  className="btn-secondary py-1.5! text-xs!"
                >
                  <RotateCcw className="size-3.5" aria-hidden />
                  Retry
                </button>
              ) : null}
              <button type="button" onClick={() => onDismiss(job.download_id)} className="btn-ghost py-1.5! text-xs!">
                Dismiss
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </article>
  );
}

export default DownloadCard;

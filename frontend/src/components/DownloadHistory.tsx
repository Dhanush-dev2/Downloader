import { Download, FileVideo, History, RefreshCw, Trash2 } from 'lucide-react';

import type { HistoryItem } from '../types';
import { formatBytes, formatRelativeDate, formatTime, statusLabel, truncate } from '../utils/format';
import { triggerFileDownload } from '../utils/download';
import EmptyState from './EmptyState';
import ErrorMessage from './ErrorMessage';
import LoadingState from './LoadingState';

interface DownloadHistoryProps {
  items: HistoryItem[];
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onClear: () => void;
  onOpenDownload: (item: HistoryItem) => void;
}

function StatusPill({ status }: { status: string }) {
  const classes: Record<string, string> = {
    completed: 'badge-success',
    failed: 'badge-danger',
    downloading: 'badge-brand',
    processing: 'badge-brand',
    analyzing: 'badge-brand',
    queued: 'badge',
    cancelled: 'badge',
    expired: 'badge',
  };
  return <span className={`${classes[status] ?? 'badge'} normal-case`}>{statusLabel(status)}</span>;
}

export function DownloadHistory({
  items,
  loading,
  error,
  onRefresh,
  onClear,
  onOpenDownload,
}: DownloadHistoryProps) {
  const hasFinished = items.some((item) => item.status !== 'downloading' && item.status !== 'processing');

  return (
    <section className="space-y-4" aria-labelledby="history-heading">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="history-heading" className="text-sm font-semibold tracking-wide text-white uppercase">
          History {items.length > 0 ? <span className="text-slate-500">({items.length})</span> : null}
        </h2>
        <div className="flex items-center gap-2">
          <button type="button" onClick={onRefresh} className="btn-ghost py-2! text-xs!" aria-label="Refresh history">
            <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden />
            Refresh
          </button>
          <button
            type="button"
            onClick={onClear}
            disabled={!hasFinished}
            className="btn-ghost py-2! text-xs!"
          >
            <Trash2 className="size-3.5" aria-hidden />
            Clear finished
          </button>
        </div>
      </div>

      {error ? <ErrorMessage message={error} title="History unavailable" onRetry={onRefresh} /> : null}

      {loading && items.length === 0 ? (
        <LoadingState variant="skeleton" rows={4} label="Loading download history" />
      ) : null}

      {!loading && items.length === 0 && !error ? (
        <EmptyState
          icon={History}
          title="No downloads yet"
          description="Analyse a public media URL on the Home page and your downloads will show up here, with real progress and a link to the finished file."
        />
      ) : null}

      {items.length > 0 ? (
        <ul className="space-y-2.5">
          {items.map((item) => {
            const meta = [item.source, item.quality_label, item.output_format?.toUpperCase()]
              .filter(Boolean)
              .join(' · ');

            return (
              <li
                key={item.download_id}
                className="glass-card flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04]">
                    <FileVideo className="size-4 text-brand-300" aria-hidden />
                  </span>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-white" title={item.title}>
                      {truncate(item.title, 56)}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-400">
                      {meta || 'Media'}
                      {item.filesize ? ` · ${formatBytes(item.filesize)}` : ''}
                    </p>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {formatRelativeDate(item.created_at)}
                      {formatTime(item.created_at) ? ` · ${formatTime(item.created_at)}` : ''}
                    </p>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-3">
                  <StatusPill status={item.status} />
                  {item.downloadable ? (
                    <button
                      type="button"
                      onClick={() => triggerFileDownload(item.download_id)}
                      className="btn-secondary px-3! py-1.5! text-xs!"
                    >
                      <Download className="size-3.5" aria-hidden />
                      Download
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => onOpenDownload(item)}
                      className="btn-ghost px-3! py-1.5! text-xs!"
                    >
                      View
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}

export default DownloadHistory;

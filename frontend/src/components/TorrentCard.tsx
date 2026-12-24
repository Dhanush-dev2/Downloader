import { ArrowDown, ArrowUp, Ban, CheckCircle2, Download, Pause, Play, Users, X } from 'lucide-react';

import type { TorrentStatusResponse } from '../types';
import { isActiveStatus } from '../types';
import { triggerTorrentFileDownload } from '../utils/download';
import { formatBytes, formatSpeed, statusLabel, truncate } from '../utils/format';
import DownloadProgress from './DownloadProgress';
import ErrorMessage from './ErrorMessage';

const MAX_VISIBLE_FILES = 200;

interface TorrentCardProps {
  torrent: TorrentStatusResponse;
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onCancel: (id: string) => void;
  onDismiss: (id: string) => void;
  busy?: boolean;
}

function badgeClass(status: TorrentStatusResponse['status']): string {
  if (status === 'completed') return 'badge-success';
  if (status === 'failed') return 'badge-danger';
  if (status === 'cancelled' || status === 'expired') return 'badge';
  return 'badge-brand';
}

export function TorrentCard({
  torrent,
  onPause,
  onResume,
  onCancel,
  onDismiss,
  busy = false,
}: TorrentCardProps) {
  const active = isActiveStatus(torrent.status);
  const finished = torrent.status === 'completed';
  const selectedFiles = torrent.files.filter((entry) => entry.selected);
  const visibleFiles = selectedFiles.slice(0, MAX_VISIBLE_FILES);
  const downloadRate = torrent.download_rate > 0 ? torrent.download_rate : null;

  return (
    <article
      className="glass-panel animate-fade-up overflow-hidden"
      aria-labelledby={`torrent-${torrent.download_id}`}
    >
      <div className="flex flex-col gap-4 p-5">
        <header className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3">
            <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
              <ArrowDown className="size-4 text-brand-300" aria-hidden />
            </span>
            <div className="min-w-0">
              <h3
                id={`torrent-${torrent.download_id}`}
                className="truncate text-sm font-semibold text-white"
                title={torrent.title}
              >
                {truncate(torrent.title, 62)}
              </h3>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-400">
                <span>
                  {torrent.selected_count} of {torrent.file_count} file
                  {torrent.file_count === 1 ? '' : 's'}
                </span>
                <span className="font-mono text-[11px] text-slate-500" title={torrent.info_hash}>
                  {truncate(torrent.info_hash, 16)}
                </span>
              </p>
            </div>
          </div>

          <div className="flex shrink-0 flex-col items-end gap-1.5">
            <span className={`${badgeClass(torrent.status)} normal-case`}>
              {torrent.status === 'completed' ? <CheckCircle2 className="size-3" aria-hidden /> : null}
              {torrent.status === 'cancelled' ? <Ban className="size-3" aria-hidden /> : null}
              {statusLabel(torrent.status)}
            </span>
            {torrent.paused && active ? (
              <span className="badge border-amber-400/30 bg-amber-500/10 text-amber-200 normal-case">
                Paused
              </span>
            ) : null}
          </div>
        </header>

        {active ? (
          <>
            <DownloadProgress
              status={torrent.status}
              progress={torrent.progress}
              speed={downloadRate ? formatSpeed(downloadRate) : null}
              speedBytes={downloadRate}
              eta={torrent.eta}
              downloadedBytes={torrent.downloaded_bytes}
              totalBytes={torrent.total_size > 0 ? torrent.total_size : null}
            />

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
              <span className="inline-flex items-center gap-1.5">
                <Users className="size-3.5" aria-hidden />
                <span className="font-mono tabular-nums">{torrent.peers}</span> peers
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="font-mono tabular-nums">{torrent.seeds}</span> seeds
              </span>
              {torrent.upload_rate > 0 ? (
                <span className="inline-flex items-center gap-1.5">
                  <ArrowUp className="size-3.5" aria-hidden />
                  <span className="font-mono tabular-nums">{formatSpeed(torrent.upload_rate)}</span>
                </span>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {torrent.paused ? (
                <button
                  type="button"
                  onClick={() => onResume(torrent.download_id)}
                  disabled={busy}
                  className="btn-secondary px-3.5! py-2! text-xs!"
                >
                  <Play className="size-3.5" aria-hidden />
                  {busy ? 'Resuming…' : 'Resume'}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => onPause(torrent.download_id)}
                  disabled={busy}
                  className="btn-secondary px-3.5! py-2! text-xs!"
                >
                  <Pause className="size-3.5" aria-hidden />
                  {busy ? 'Pausing…' : 'Pause'}
                </button>
              )}
              <button
                type="button"
                onClick={() => onCancel(torrent.download_id)}
                disabled={busy}
                className="btn-danger px-3.5! py-2! text-xs!"
              >
                <X className="size-3.5" aria-hidden />
                {busy ? 'Cancelling…' : 'Cancel'}
              </button>
              <span className="text-xs text-slate-500">
                Partial files are deleted when a torrent is cancelled.
              </span>
            </div>
          </>
        ) : null}

        {visibleFiles.length > 0 ? (
          <ul className="max-h-72 overflow-y-auto rounded-xl border border-white/8 bg-white/[0.02]">
            {visibleFiles.map((entry) => {
              const percent =
                entry.size > 0 ? Math.min(100, Math.max(0, (entry.downloaded / entry.size) * 100)) : 0;
              return (
                <li
                  key={entry.index}
                  className="flex items-center gap-3 border-b border-white/5 px-3 py-2 last:border-b-0"
                >
                  <span className="w-9 shrink-0 font-mono text-xs text-slate-500 tabular-nums">
                    {String(entry.index).padStart(2, '0')}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm text-slate-200" title={entry.path}>
                      {entry.path}
                    </span>
                    {active || (finished && percent < 100) ? (
                      <span className="mt-1 block h-1 w-full overflow-hidden rounded-full bg-white/8">
                        <span
                          className="block h-full rounded-full bg-gradient-to-r from-brand-400 to-brand-600 transition-[width] duration-300"
                          style={{ width: `${percent}%` }}
                        />
                      </span>
                    ) : null}
                  </span>
                  <span className="shrink-0 font-mono text-xs text-slate-400 tabular-nums">
                    {formatBytes(entry.size)}
                  </span>
                  {finished && torrent.downloadable ? (
                    <button
                      type="button"
                      onClick={() => triggerTorrentFileDownload(torrent.download_id, entry.index)}
                      className="btn-secondary shrink-0 px-2.5! py-1! text-[11px]!"
                    >
                      <Download className="size-3" aria-hidden />
                      Save
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}

        {selectedFiles.length > MAX_VISIBLE_FILES ? (
          <p className="text-[11px] text-slate-500">
            Showing the first {MAX_VISIBLE_FILES} of {selectedFiles.length} selected files.
          </p>
        ) : null}

        {torrent.status === 'failed' ? (
          <ErrorMessage
            code={torrent.error_code}
            message={torrent.error ?? 'The torrent download failed.'}
          />
        ) : null}

        {torrent.status === 'cancelled' || torrent.status === 'expired' ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-slate-400">
              {torrent.status === 'cancelled'
                ? 'This torrent was cancelled and its partial files were removed.'
                : 'The temporary files expired. Start the torrent again to get a fresh copy.'}
            </p>
            <button
              type="button"
              onClick={() => onDismiss(torrent.download_id)}
              className="btn-ghost py-1.5! text-xs!"
            >
              Dismiss
            </button>
          </div>
        ) : null}

        {finished ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-slate-400">
              {torrent.total_size > 0 ? formatBytes(torrent.total_size) : 'Ready to save'}
              {' · files are removed after the retention window.'}
            </p>
            <button
              type="button"
              onClick={() => onDismiss(torrent.download_id)}
              className="btn-ghost py-1.5! text-xs!"
            >
              Dismiss
            </button>
          </div>
        ) : null}
      </div>
    </article>
  );
}

export default TorrentCard;

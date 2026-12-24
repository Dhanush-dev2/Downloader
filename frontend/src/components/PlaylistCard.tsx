import { Ban, CheckCircle2, Download, ListMusic, X } from 'lucide-react';

import type { PlaylistStatusResponse, PlaylistTrackStatus } from '../types';
import { isActiveStatus } from '../types';
import { triggerFileDownload } from '../utils/download';
import { formatBytes, statusLabel, truncate } from '../utils/format';

const MAX_VISIBLE_TRACKS = 200;

interface PlaylistCardProps {
  playlist: PlaylistStatusResponse;
  onCancel: (id: string) => void;
  onDismiss: (id: string) => void;
  cancelling?: boolean;
}

function trackBadgeClass(status: string): string {
  if (status === 'completed') return 'badge-success';
  if (status === 'failed') return 'badge-danger';
  if (isActiveStatus(status as PlaylistTrackStatus['status'])) return 'badge-brand';
  return 'badge';
}

function TrackRow({ track }: { track: PlaylistTrackStatus }) {
  const active = isActiveStatus(track.status);
  return (
    <li className="flex items-center gap-3 border-b border-white/5 px-3 py-2 last:border-b-0">
      <span className="w-8 shrink-0 font-mono text-xs text-slate-500 tabular-nums">
        {String(track.index).padStart(2, '0')}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm text-slate-200" title={track.title}>
          {track.title}
        </span>
        {active ? (
          <span className="mt-1 block h-1 w-full overflow-hidden rounded-full bg-white/8">
            <span
              className="block h-full rounded-full bg-gradient-to-r from-brand-400 to-brand-600 transition-[width] duration-300"
              style={{ width: `${Math.min(100, Math.max(0, track.progress))}%` }}
            />
          </span>
        ) : null}
        {track.filename ? (
          <span className="block truncate font-mono text-[11px] text-slate-500">{track.filename}</span>
        ) : null}
        {track.error ? (
          <span className="block truncate text-[11px] text-red-300/90">{track.error}</span>
        ) : null}
      </span>
      <span className={`${trackBadgeClass(track.status)} shrink-0 normal-case`}>
        {statusLabel(track.status)}
      </span>
      {track.downloadable ? (
        <button
          type="button"
          onClick={() => triggerFileDownload(track.download_id)}
          className="btn-secondary shrink-0 px-2.5! py-1! text-[11px]!"
        >
          <Download className="size-3" aria-hidden />
          Save
        </button>
      ) : null}
    </li>
  );
}

export function PlaylistCard({ playlist, onCancel, onDismiss, cancelling = false }: PlaylistCardProps) {
  const active = isActiveStatus(playlist.status);
  const overall = Math.min(100, Math.max(0, playlist.progress));
  const visibleTracks = playlist.tracks.slice(0, MAX_VISIBLE_TRACKS);
  const summary = [
    `${playlist.completed_count}/${playlist.total_count} done`,
    playlist.failed_count > 0 ? `${playlist.failed_count} failed` : null,
    playlist.output_format ? playlist.output_format.toUpperCase() : null,
  ]
    .filter(Boolean)
    .join(' · ');

  const badgeClass =
    playlist.status === 'completed'
      ? 'badge-success'
      : playlist.status === 'partial'
        ? 'badge border-amber-400/30 bg-amber-500/10 text-amber-200'
        : playlist.status === 'failed'
          ? 'badge-danger'
          : 'badge-brand';

  return (
    <article className="glass-panel animate-fade-up overflow-hidden" aria-labelledby={`playlist-${playlist.playlist_id}`}>
      <div className="flex flex-col gap-4 p-5">
        <header className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3">
            <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
              <ListMusic className="size-4 text-brand-300" aria-hidden />
            </span>
            <div className="min-w-0">
              <h3
                id={`playlist-${playlist.playlist_id}`}
                className="truncate text-sm font-semibold text-white"
                title={playlist.title}
              >
                {truncate(playlist.title, 62)}
              </h3>
              <p className="mt-0.5 text-xs text-slate-400">
                {summary}
                {playlist.source ? ` · ${playlist.source}` : ''}
              </p>
            </div>
          </div>
          <span className={`${badgeClass} shrink-0 normal-case`}>
            {playlist.status === 'completed' ? <CheckCircle2 className="size-3" aria-hidden /> : null}
            {playlist.status === 'cancelled' ? <Ban className="size-3" aria-hidden /> : null}
            {statusLabel(playlist.status)}
          </span>
        </header>

        <div className="space-y-2">
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-sm font-medium text-slate-200">Playlist</span>
            <span className="font-mono text-sm font-semibold text-white tabular-nums">
              {overall.toFixed(0)}%
            </span>
          </div>
          <div
            role="progressbar"
            aria-label="Playlist progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(overall)}
            className="h-2.5 w-full overflow-hidden rounded-full bg-white/8"
          >
            <div
              className="h-full rounded-full bg-gradient-to-r from-brand-400 to-brand-600 transition-[width] duration-300 ease-out"
              style={{ width: `${overall}%` }}
            />
          </div>
          {playlist.current_index ? (
            <p className="text-xs text-slate-400">
              Track {playlist.current_index} of {playlist.total_count}
              {playlist.current_title ? ` · ${truncate(playlist.current_title, 44)}` : ''}
            </p>
          ) : (
            <p className="text-xs text-slate-400">{summary}</p>
          )}
        </div>

        {visibleTracks.length > 0 ? (
          <ul className="max-h-72 overflow-y-auto rounded-xl border border-white/8 bg-white/[0.02]">
            {visibleTracks.map((track) => (
              <TrackRow key={track.download_id} track={track} />
            ))}
          </ul>
        ) : null}

        {playlist.tracks.length > MAX_VISIBLE_TRACKS ? (
          <p className="text-[11px] text-slate-500">
            Showing the first {MAX_VISIBLE_TRACKS} of {playlist.tracks.length} tracks.
          </p>
        ) : null}

        {playlist.error ? <p className="text-xs text-amber-200/90">{playlist.error}</p> : null}

        <div className="flex flex-wrap items-center gap-2">
          {active ? (
            <button
              type="button"
              onClick={() => onCancel(playlist.playlist_id)}
              disabled={cancelling}
              className="btn-danger px-3.5! py-2! text-xs!"
            >
              <X className="size-3.5" aria-hidden />
              {cancelling ? 'Cancelling…' : 'Cancel playlist'}
            </button>
          ) : (
            <button type="button" onClick={() => onDismiss(playlist.playlist_id)} className="btn-ghost py-2! text-xs!">
              Dismiss
            </button>
          )}
          {!active && playlist.completed_count > 1 ? (
            <span className="text-xs text-slate-500">
              {playlist.completed_count} files · {formatBytes(
                playlist.tracks.reduce((total, track) => total + (track.total_bytes ?? 0), 0),
              )}{' '}
              total
            </span>
          ) : null}
          {active ? (
            <span className="text-xs text-slate-500">
              Each track is a separate file and is saved when it finishes.
            </span>
          ) : null}
        </div>
      </div>
    </article>
  );
}

export default PlaylistCard;

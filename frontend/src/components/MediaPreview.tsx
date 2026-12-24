import { Clock, Film, Globe, HardDrive, Link2, ListMusic, Radio, User } from 'lucide-react';
import { useState } from 'react';

import type { AnalyzeResponse } from '../types';
import { formatBytes, formatDuration } from '../utils/format';

interface MediaPreviewProps {
  analysis: AnalyzeResponse;
}

export function MediaPreview({ analysis }: MediaPreviewProps) {
  const [thumbnailFailed, setThumbnailFailed] = useState(false);
  const showThumbnail = Boolean(analysis.thumbnail) && !thumbnailFailed;

  const isPlaylist = analysis.type === 'playlist';

  const meta = [
    analysis.uploader ? { icon: User, label: analysis.uploader } : null,
    !isPlaylist && analysis.duration
      ? { icon: Clock, label: formatDuration(analysis.duration) }
      : null,
    isPlaylist
      ? { icon: ListMusic, label: `${analysis.entry_count} track${analysis.entry_count === 1 ? '' : 's'}` }
      : null,
    analysis.is_live ? { icon: Radio, label: 'Live stream' } : null,
    analysis.direct ? { icon: Link2, label: 'Direct file' } : null,
  ].filter((item): item is { icon: typeof User; label: string } => item !== null);

  return (
    <section
      aria-label="Analysed media"
      className="glass-panel animate-fade-up overflow-hidden"
    >
      <div className="flex flex-col gap-5 p-5 sm:flex-row">
        <div className="relative aspect-video w-full shrink-0 overflow-hidden rounded-xl border border-white/10 bg-ink-900 sm:w-56">
          {showThumbnail ? (
            <img
              src={analysis.thumbnail ?? ''}
              alt=""
              loading="lazy"
              referrerPolicy="no-referrer"
              onError={() => setThumbnailFailed(true)}
              className="size-full object-cover"
            />
          ) : (
            <div className="flex size-full items-center justify-center bg-gradient-to-br from-brand-500/15 to-transparent">
              <Film className="size-8 text-brand-300/60" aria-hidden />
            </div>
          )}
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="badge-brand">
              <Globe className="size-3" aria-hidden />
              {analysis.source}
            </span>
            {isPlaylist ? (
              <span className="badge-brand">
                <ListMusic className="size-3" aria-hidden />
                Playlist
              </span>
            ) : null}
            {analysis.is_live ? (
              <span className="badge-danger">
                <Radio className="size-3" aria-hidden />
                Live
              </span>
            ) : null}
            {analysis.direct ? (
              <span className="badge">
                <HardDrive className="size-3" aria-hidden />
                Direct link
              </span>
            ) : null}
          </div>

          <h2 className="mt-3 line-clamp-2 text-lg font-semibold break-words text-white sm:text-xl">
            {analysis.title}
          </h2>

          {meta.length > 0 ? (
            <ul className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm text-slate-400">
              {meta.map((item) => {
                const Icon = item.icon;
                return (
                  <li key={item.label} className="inline-flex items-center gap-1.5">
                    <Icon className="size-3.5 text-slate-500" aria-hidden />
                    <span className="truncate">{item.label}</span>
                  </li>
                );
              })}
            </ul>
          ) : null}

          <p className="mt-3 text-xs text-slate-500">
            {isPlaylist
              ? `${analysis.entry_count} track${analysis.entry_count === 1 ? '' : 's'} found · choose what to download`
              : `${analysis.formats.length} format${analysis.formats.length === 1 ? '' : 's'} available`}
            {!isPlaylist && analysis.formats[0]?.filesize
              ? ` · up to ${formatBytes(
                  analysis.formats.reduce<number | null>(
                    (largest, format) =>
                      format.filesize && (largest === null || format.filesize > largest)
                        ? format.filesize
                        : largest,
                    null,
                  ),
                )}`
              : ''}
          </p>
        </div>
      </div>

      {analysis.warnings.length > 0 ? (
        <div className="border-t border-white/8 bg-amber-500/5 px-5 py-3">
          <ul className="space-y-1.5 text-xs leading-relaxed text-amber-200/90">
            {analysis.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

export default MediaPreview;

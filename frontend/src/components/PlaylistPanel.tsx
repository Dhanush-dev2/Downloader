import { CheckSquare, ListMusic, Square } from 'lucide-react';
import { useCallback, useMemo, useState } from 'react';

import type { AnalyzeResponse } from '../types';
import { formatDuration } from '../utils/format';

/** Fixed row height keeps the windowed list cheap and flicker-free. */
const ROW_HEIGHT = 56;
const VIEWPORT_HEIGHT = 340;
const OVERSCAN = 6;
/** Only windowed rendering happens inside the list; the count stays exact. */

interface PlaylistPanelProps {
  analysis: AnalyzeResponse;
  selected: ReadonlySet<number>;
  onToggle: (index: number) => void;
  onSelectAll: () => void;
  onDeselectAll: () => void;
  disabled?: boolean;
}

export function PlaylistPanel({
  analysis,
  selected,
  onToggle,
  onSelectAll,
  onDeselectAll,
  disabled = false,
}: PlaylistPanelProps) {
  const entries = analysis.entries;
  const [scrollTop, setScrollTop] = useState(0);

  const onScroll = useCallback((event: React.UIEvent<HTMLDivElement>) => {
    setScrollTop(event.currentTarget.scrollTop);
  }, []);

  const window = useMemo(() => {
    const first = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
    const visible = Math.ceil(VIEWPORT_HEIGHT / ROW_HEIGHT) + OVERSCAN * 2;
    const last = Math.min(entries.length, first + visible);
    return { first, last };
  }, [entries.length, scrollTop]);

  const visibleEntries = entries.slice(window.first, window.last);
  const selectedCount = selected.size;

  return (
    <section className="glass-panel animate-fade-up p-5" aria-labelledby="playlist-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="badge-brand mb-2 w-fit">
            <ListMusic className="size-3" aria-hidden />
            Playlist
          </span>
          <h2 id="playlist-heading" className="truncate text-lg font-semibold text-white" title={analysis.title}>
            {analysis.title}
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            {analysis.entry_count} track{analysis.entry_count === 1 ? '' : 's'}
            {analysis.source ? ` · ${analysis.source}` : ''}
            {selectedCount > 0 ? ` · ${selectedCount} selected` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onSelectAll}
            disabled={disabled || selectedCount === entries.length}
            className="btn-secondary px-3! py-1.5! text-xs!"
          >
            <CheckSquare className="size-3.5" aria-hidden />
            Select All
          </button>
          <button
            type="button"
            onClick={onDeselectAll}
            disabled={disabled || selectedCount === 0}
            className="btn-ghost px-3! py-1.5! text-xs!"
          >
            <Square className="size-3.5" aria-hidden />
            Deselect All
          </button>
        </div>
      </div>

      <div
        role="group"
        aria-label="Playlist tracks"
        onScroll={onScroll}
        className="mt-4 overflow-y-auto rounded-xl border border-white/8 bg-white/[0.02]"
        style={{ height: Math.min(VIEWPORT_HEIGHT, Math.max(ROW_HEIGHT, entries.length * ROW_HEIGHT)) }}
      >
        <div className="relative" style={{ height: entries.length * ROW_HEIGHT }}>
          {visibleEntries.map((entry, offset) => {
            const position = window.first + offset;
            const checked = selected.has(entry.index);
            return (
              <label
                key={`${entry.index}-${entry.url}`}
                className={[
                  'absolute inset-x-0 flex cursor-pointer items-center gap-3 border-b border-white/5 px-3 transition-colors',
                  checked ? 'bg-brand-500/10' : 'hover:bg-white/[0.04]',
                  disabled ? 'cursor-not-allowed opacity-60' : '',
                ].join(' ')}
                style={{ top: position * ROW_HEIGHT, height: ROW_HEIGHT }}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={disabled}
                  onChange={() => onToggle(entry.index)}
                  className="size-4 shrink-0 accent-brand-500"
                  aria-label={`Download ${entry.title}`}
                />
                <span className="w-8 shrink-0 font-mono text-xs text-slate-500 tabular-nums">
                  {String(entry.index).padStart(2, '0')}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm text-slate-200" title={entry.title}>
                    {entry.title}
                  </span>
                  {entry.uploader ? (
                    <span className="block truncate text-[11px] text-slate-500">{entry.uploader}</span>
                  ) : null}
                </span>
                {entry.duration ? (
                  <span className="shrink-0 font-mono text-xs text-slate-500 tabular-nums">
                    {formatDuration(entry.duration)}
                  </span>
                ) : null}
              </label>
            );
          })}
        </div>
      </div>

      {analysis.entry_count > entries.length ? (
        <p className="mt-2 text-[11px] text-amber-200/80">
          Only the first {entries.length} tracks were analysed. Download them, then analyse again to
          continue.
        </p>
      ) : null}
    </section>
  );
}

export default PlaylistPanel;

import { CheckSquare, FileUp, Link2, Magnet, Search, Square, Upload, X } from 'lucide-react';
import { useCallback, useMemo, useRef, useState } from 'react';

import { useDownloads } from '../context/DownloadContext';
import { useToast } from '../hooks/useToast';
import { api, ApiError } from '../services/api';
import type { TorrentMetadataResponse } from '../types';
import { formatBytes, truncate } from '../utils/format';
import ErrorMessage from './ErrorMessage';
import LoadingState from './LoadingState';

interface UiError {
  code?: string;
  message: string;
  hint?: string;
}

type Source = 'magnet' | 'file';
type Busy = 'idle' | 'inspecting' | 'starting';

/**
 * Torrent entry point: inspect a magnet link or `.torrent` upload, choose files
 * and start a download. All validation and orchestration live on the server;
 * this panel only sends explicit file indexes and surfaces real errors.
 */
export function TorrentPanel() {
  const { push } = useToast();
  const { startTorrentMagnet, startTorrentFile } = useDownloads();

  const [source, setSource] = useState<Source>('magnet');
  const [magnet, setMagnet] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [metadata, setMetadata] = useState<TorrentMetadataResponse | null>(null);
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [busy, setBusy] = useState<Busy>('idle');
  const [error, setError] = useState<UiError | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const inspecting = busy === 'inspecting';
  const starting = busy === 'starting';
  const canInspect = source === 'magnet' ? magnet.trim().length > 0 : file !== null;

  const selectableFiles = useMemo(
    () => (metadata?.files ?? []).filter((entry) => entry.selectable),
    [metadata],
  );
  const selectedFiles = useMemo(
    () => selectableFiles.filter((entry) => selected.has(entry.index)),
    [selectableFiles, selected],
  );
  const selectedSize = useMemo(
    () => selectedFiles.reduce((total, entry) => total + entry.size, 0),
    [selectedFiles],
  );

  const describeError = (caught: unknown, fallback: string): UiError => {
    if (caught instanceof ApiError) {
      let hint: string | undefined;
      if (caught.code === 'RATE_LIMITED' && caught.retryAfter) {
        hint = `Try again in about ${caught.retryAfter} second(s).`;
      } else if (caught.code === 'UNSUPPORTED_SOURCE') {
        hint = 'Torrent support is switched off on this server (TORRENT_ENABLED).';
      } else if (caught.code === 'TOO_LARGE') {
        hint = 'Choose fewer or smaller files.';
      }
      return { code: caught.code, message: caught.message, hint };
    }
    return { message: fallback };
  };

  const resetResult = useCallback(() => {
    setMetadata(null);
    setSelected(new Set());
  }, []);

  const switchSource = useCallback(
    (next: Source) => {
      if (busy !== 'idle') return;
      setSource(next);
      setError(null);
      resetResult();
    },
    [busy, resetResult],
  );

  const handleInspect = useCallback(async () => {
    if (!canInspect || busy !== 'idle') return;
    setBusy('inspecting');
    setError(null);
    resetResult();
    try {
      const result =
        source === 'magnet'
          ? await api.torrentMetadata(magnet.trim())
          : await api.torrentMetadataFile(file as File);
      setMetadata(result);
      setSelected(new Set(result.files.filter((entry) => entry.selectable).map((entry) => entry.index)));
      if (result.file_count === 0) {
        push({ variant: 'warning', title: 'This torrent has no files to download' });
      }
    } catch (caught) {
      setError(describeError(caught, 'The torrent metadata could not be read.'));
    } finally {
      setBusy('idle');
    }
  }, [busy, canInspect, file, magnet, push, resetResult, source]);

  const toggle = useCallback((index: number) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(index)) {
        next.delete(index);
      } else {
        next.add(index);
      }
      return next;
    });
  }, []);

  const selectAll = useCallback(() => {
    setSelected(new Set(selectableFiles.map((entry) => entry.index)));
  }, [selectableFiles]);

  const clearSelection = useCallback(() => setSelected(new Set()), []);

  const handleStart = useCallback(async () => {
    if (!metadata || busy !== 'idle') return;
    const indexes = [...selected].sort((a, b) => a - b);
    if (indexes.length === 0) {
      // An empty selection must never be read as "download everything".
      setError({ code: 'INVALID_URL', message: 'Select at least one file to download.' });
      return;
    }

    setBusy('starting');
    setError(null);
    try {
      if (source === 'magnet') {
        await startTorrentMagnet({ url: magnet.trim(), file_indexes: indexes });
      } else {
        await startTorrentFile(file as File, indexes);
      }
      push({
        variant: 'info',
        title: 'Torrent queued',
        description: `${indexes.length} file${indexes.length === 1 ? '' : 's'} selected. Live progress appears below.`,
      });
    } catch (caught) {
      setError(describeError(caught, 'The torrent download could not be started.'));
    } finally {
      setBusy('idle');
    }
  }, [busy, file, magnet, metadata, push, selected, source, startTorrentFile, startTorrentMagnet]);

  return (
    <section className="glass-panel animate-fade-up p-6 sm:p-8" aria-labelledby="torrent-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="badge-brand mb-2 w-fit">
            <Magnet className="size-3" aria-hidden />
            BitTorrent
          </span>
          <h2 id="torrent-heading" className="text-xl font-bold tracking-tight text-white sm:text-2xl">
            Download a torrent
          </h2>
          <p className="mt-1 max-w-xl text-sm leading-relaxed text-slate-400">
            Inspect a magnet link or a <span className="font-mono text-[13px]">.torrent</span> file,
            then choose exactly which files to download. Nothing downloads until you select files.
          </p>
        </div>
      </div>

      <div
        role="tablist"
        aria-label="Torrent source"
        className="mt-5 inline-flex rounded-xl border border-white/10 bg-white/[0.04] p-1"
      >
        {(
          [
            { id: 'magnet' as const, label: 'Magnet link', icon: Link2 },
            { id: 'file' as const, label: '.torrent file', icon: Upload },
          ] as const
        ).map(({ id, label, icon: Icon }) => {
          const active = source === id;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={active}
              disabled={busy !== 'idle'}
              onClick={() => switchSource(id)}
              className={[
                'inline-flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-medium transition-colors',
                active ? 'bg-brand-500 text-white' : 'text-slate-300 hover:text-white',
                busy !== 'idle' ? 'cursor-not-allowed opacity-60' : '',
              ].join(' ')}
            >
              <Icon className="size-4" aria-hidden />
              {label}
            </button>
          );
        })}
      </div>

      <div className="mt-4 flex flex-col gap-3 sm:flex-row">
        {source === 'magnet' ? (
          <div className="relative flex-1">
            <Link2
              className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-slate-500"
              aria-hidden
            />
            <input
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              value={magnet}
              disabled={busy !== 'idle'}
              onChange={(event) => setMagnet(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !inspecting) {
                  event.preventDefault();
                  void handleInspect();
                }
              }}
              placeholder="magnet:?xt=urn:btih:…"
              aria-label="Magnet URI"
              className="input-field h-14 pr-10! pl-12! font-mono text-sm"
            />
            {magnet ? (
              <button
                type="button"
                onClick={() => setMagnet('')}
                disabled={busy !== 'idle'}
                className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded-lg p-2 text-slate-400 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-40"
                aria-label="Clear the magnet field"
              >
                <X className="size-4" aria-hidden />
              </button>
            ) : null}
          </div>
        ) : (
          <div className="flex flex-1 items-center gap-3 rounded-xl border border-white/12 bg-ink-900/70 px-4 py-3">
            <input
              ref={fileInputRef}
              type="file"
              accept=".torrent,application/x-bittorrent"
              className="sr-only"
              onChange={(event) => {
                const picked = event.target.files?.[0] ?? null;
                setFile(picked);
                setError(null);
                resetResult();
              }}
            />
            <FileUp className="size-5 shrink-0 text-slate-500" aria-hidden />
            <span className="min-w-0 flex-1 truncate text-sm text-slate-300" title={file?.name}>
              {file ? truncate(file.name, 48) : 'No .torrent file chosen'}
            </span>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={busy !== 'idle'}
              className="btn-secondary shrink-0 px-3! py-2! text-xs!"
            >
              Choose file
            </button>
          </div>
        )}

        <button
          type="button"
          onClick={() => {
            void handleInspect();
          }}
          disabled={!canInspect || busy !== 'idle'}
          className="btn-primary h-14 shrink-0 px-6!"
        >
          <Search className="size-4" aria-hidden />
          {inspecting ? 'Inspecting…' : 'Inspect'}
        </button>
      </div>

      {error ? (
        <div className="mt-4">
          <ErrorMessage code={error.code} message={error.message} hint={error.hint} />
        </div>
      ) : null}

      {inspecting ? (
        <div className="mt-4">
          <LoadingState label="Resolving torrent metadata…" />
        </div>
      ) : null}

      {metadata && !inspecting ? (
        <div className="mt-5 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h3 className="truncate text-base font-semibold text-white" title={metadata.name}>
                {metadata.name}
              </h3>
              <p className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-400">
                <span>
                  {metadata.file_count} file{metadata.file_count === 1 ? '' : 's'}
                </span>
                <span>· {formatBytes(metadata.total_size)} total</span>
                <span className="font-mono text-[11px] text-slate-500" title={metadata.info_hash}>
                  {truncate(metadata.info_hash, 16)}
                </span>
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={selectAll}
                disabled={busy !== 'idle' || selected.size === selectableFiles.length}
                className="btn-secondary px-3! py-1.5! text-xs!"
              >
                <CheckSquare className="size-3.5" aria-hidden />
                Select all
              </button>
              <button
                type="button"
                onClick={clearSelection}
                disabled={busy !== 'idle' || selected.size === 0}
                className="btn-ghost px-3! py-1.5! text-xs!"
              >
                <Square className="size-3.5" aria-hidden />
                Clear
              </button>
            </div>
          </div>

          {metadata.files.length > 0 ? (
            <ul className="max-h-72 overflow-y-auto rounded-xl border border-white/8 bg-white/[0.02]">
              {metadata.files.map((entry) => {
                const checked = selected.has(entry.index);
                return (
                  <li key={entry.index} className="border-b border-white/5 last:border-b-0">
                    <label
                      className={[
                        'flex cursor-pointer items-center gap-3 px-3 py-2.5 transition-colors',
                        checked ? 'bg-brand-500/10' : 'hover:bg-white/[0.04]',
                        entry.selectable ? '' : 'cursor-not-allowed opacity-50',
                      ].join(' ')}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={busy !== 'idle' || !entry.selectable}
                        onChange={() => toggle(entry.index)}
                        className="size-4 shrink-0 accent-brand-500"
                        aria-label={`Select ${entry.path}`}
                      />
                      <span className="w-9 shrink-0 font-mono text-xs text-slate-500 tabular-nums">
                        {String(entry.index).padStart(2, '0')}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-sm text-slate-200" title={entry.path}>
                        {entry.path}
                      </span>
                      <span className="shrink-0 font-mono text-xs text-slate-400 tabular-nums">
                        {formatBytes(entry.size)}
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="text-sm text-slate-400">This torrent does not advertise any files.</p>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-slate-400">
              {selected.size} of {selectableFiles.length} selected
              {selectedSize > 0 ? ` · ${formatBytes(selectedSize)}` : ''}
            </p>
            <button
              type="button"
              onClick={() => {
                void handleStart();
              }}
              disabled={busy !== 'idle' || selected.size === 0}
              className="btn-primary"
            >
              <Magnet className="size-4" aria-hidden />
              {starting ? 'Starting…' : `Start download (${selected.size})`}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}

export default TorrentPanel;

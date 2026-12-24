import { Ban, ListMusic, Lock, PlayCircle, Sparkles } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import AnalyzeButton from '../components/AnalyzeButton';
import DownloadButton from '../components/DownloadButton';
import DownloadCard from '../components/DownloadCard';
import ErrorMessage from '../components/ErrorMessage';
import FormatSelector, { type FormatTab } from '../components/FormatSelector';
import LoadingState from '../components/LoadingState';
import MediaPreview from '../components/MediaPreview';
import PlaylistCard from '../components/PlaylistCard';
import PlaylistPanel from '../components/PlaylistPanel';
import ServiceStatus from '../components/ServiceStatus';
import TorrentCard from '../components/TorrentCard';
import TorrentPanel from '../components/TorrentPanel';
import UrlInput from '../components/UrlInput';
import { OptionChips } from '../components/VideoFormats';
import { useDownloads } from '../context/DownloadContext';
import { useToast } from '../hooks/useToast';
import { api, ApiError } from '../services/api';
import type {
  AnalyzeResponse,
  DownloadRequest,
  HealthResponse,
  MediaFormat,
  MediaKind,
  PlaylistDownloadRequest,
} from '../types';
import { isActiveStatus } from '../types';
import { formatBytes } from '../utils/format';

interface HomePageProps {
  health: HealthResponse | null;
  healthError: string | null;
  onHealthRetry: () => void;
}

interface UiError {
  code?: string;
  message: string;
  hint?: string;
}

function pickDefaultVideo(formats: MediaFormat[]): MediaFormat | null {
  const video = formats.filter((format) => format.kind === 'video');
  return video.find((format) => format.recommended) ?? video[0] ?? null;
}

function pickDefaultAudio(formats: MediaFormat[]): MediaFormat | null {
  const audio = formats.filter((format) => format.kind === 'audio');
  return audio.find((format) => format.recommended) ?? audio[0] ?? null;
}

export function HomePage({ health, healthError, onHealthRetry }: HomePageProps) {
  const { push } = useToast();
  const {
    jobsById,
    playlists,
    torrents,
    startPlaylist,
    cancelPlaylist,
    forgetPlaylist,
    pauseTorrent,
    resumeTorrent,
    cancelTorrent,
    forgetTorrent,
    start,
    cancel,
    forget,
  } = useDownloads();

  const [url, setUrl] = useState('');
  const [analysis, setAnalysis] = useState<AnalyzeResponse | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [error, setError] = useState<UiError | null>(null);

  const [tab, setTab] = useState<FormatTab>('video');
  const [selectedVideoId, setSelectedVideoId] = useState<string | null>(null);
  const [selectedAudioId, setSelectedAudioId] = useState<string | null>(null);
  const [videoContainer, setVideoContainer] = useState('mp4');
  const [audioContainer, setAudioContainer] = useState('mp3');
  const [audioBitrate, setAudioBitrate] = useState(192);

  const [jobId, setJobId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [slug, setSlug] = useState(0);

  // Playlist selection and options.
  const [playlistJobId, setPlaylistJobId] = useState<string | null>(null);
  const [playlistSelection, setPlaylistSelection] = useState<Set<number>>(() => new Set());
  const [playlistMediaType, setPlaylistMediaType] = useState<MediaKind>('audio');
  const [playlistContainer, setPlaylistContainer] = useState('mp3');
  const [playlistBitrate, setPlaylistBitrate] = useState(192);
  const [submittingPlaylist, setSubmittingPlaylist] = useState(false);
  const [torrentBusy, setTorrentBusy] = useState(false);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const lastRequest = useRef<DownloadRequest | null>(null);
  const analyzeInFlight = useRef(false);

  const job = jobId ? jobsById[jobId] : undefined;

  // Reset the selection whenever a new analysis lands.
  useEffect(() => {
    if (!analysis) return;
    setSelectedVideoId(pickDefaultVideo(analysis.formats)?.format_id ?? null);
    setSelectedAudioId(pickDefaultAudio(analysis.formats)?.format_id ?? null);
    setTab(analysis.formats.some((format) => format.kind === 'video') ? 'video' : 'audio');

    const containers = analysis.options.video_containers;
    if (containers.length > 0 && !containers.includes(videoContainer)) {
      setVideoContainer(containers.includes('mp4') ? 'mp4' : containers[0]);
    }

    const audioContainers = analysis.options.audio_containers;
    if (audioContainers.length > 0 && !audioContainers.includes(audioContainer)) {
      setAudioContainer(audioContainers.includes('mp3') ? 'mp3' : audioContainers[0]);
    }
    if (analysis.options.audio_bitrates.length > 0 && !analysis.options.audio_bitrates.includes(audioBitrate)) {
      setAudioBitrate(analysis.options.audio_bitrates[0]);
    }
    setJobId(null);
    setPlaylistJobId(null);

    if (analysis.type === 'playlist') {
      setPlaylistSelection(new Set(analysis.entries.map((entry) => entry.index)));
      const audioContainers = analysis.options.audio_containers;
      setPlaylistContainer(audioContainers.includes('mp3') ? 'mp3' : audioContainers[0] ?? 'original');
      if (analysis.options.audio_bitrates.length > 0) {
        setPlaylistBitrate(analysis.options.audio_bitrates[0]);
      }
    }
    // Intentionally only re-runs when the analysed URL changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis?.url, slug]);

  const selectedVideo = useMemo(
    () => analysis?.formats.find((format) => format.format_id === selectedVideoId) ?? null,
    [analysis, selectedVideoId],
  );
  const selectedAudio = useMemo(
    () => analysis?.formats.find((format) => format.format_id === selectedAudioId) ?? null,
    [analysis, selectedAudioId],
  );

  const activeSelection = tab === 'video' ? selectedVideo : selectedAudio;

  const selectionSummary = useMemo(() => {
    if (!activeSelection) return null;
    if (tab === 'video') {
      return [activeSelection.height ? `${activeSelection.height}p` : activeSelection.label, videoContainer.toUpperCase()]
        .filter(Boolean)
        .join(' ');
    }
    return [audioContainer === 'original' ? 'original audio' : audioContainer.toUpperCase(), audioContainer === 'original' ? null : `${audioBitrate} kbps`]
      .filter(Boolean)
      .join(' ');
  }, [activeSelection, tab, videoContainer, audioContainer, audioBitrate]);

  const jobActive = job ? isActiveStatus(job.status) : false;
  const downloadBusy = submitting || jobActive;

  // ------------------------------------------------------------------ analyze
  const handleAnalyze = useCallback(async () => {
    const candidate = url.trim();
    if (!candidate) {
      setError({ code: 'INVALID_URL', message: 'Please paste a media URL first.' });
      inputRef.current?.focus();
      return;
    }
    if (analyzeInFlight.current) return; // prevent duplicate requests

    analyzeInFlight.current = true;
    setAnalyzing(true);
    setError(null);
    setAnalysis(null);

    try {
      const result = await api.analyze(candidate);
      setAnalysis(result);
      setSlug((value) => value + 1);
      if (result.warnings.length > 0) {
        push({ variant: 'warning', title: 'Heads up', description: result.warnings[0] });
      }
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError({
          code: caught.code,
          message: caught.message,
          hint:
            caught.code === 'RATE_LIMITED' && caught.retryAfter
              ? `Try again in about ${caught.retryAfter} second(s).`
              : undefined,
        });
      } else {
        setError({ message: 'Something went wrong while analysing this URL.' });
      }
    } finally {
      analyzeInFlight.current = false;
      setAnalyzing(false);
    }
  }, [push, url]);

  // ----------------------------------------------------------------- download
  const handleDownload = useCallback(async () => {
    if (!analysis || !activeSelection || downloadBusy) return;

    const payload: DownloadRequest = {
      url: analysis.url,
      format_id: activeSelection.format_id,
      media_type: tab,
      output_format: tab === 'video' ? videoContainer : audioContainer,
      audio_bitrate: tab === 'audio' && audioContainer !== 'original' ? audioBitrate : null,
      quality_label: selectionSummary,
    };

    setSubmitting(true);
    setError(null);
    try {
      lastRequest.current = payload;
      const created = await start(payload);
      setJobId(created.download_id);
      push({
        variant: 'info',
        title: 'Download queued',
        description: 'Progress below is reported live by the download engine.',
      });
    } catch (caught) {
      const apiError = caught instanceof ApiError ? caught : null;
      setError({
        code: apiError?.code,
        message: apiError?.message ?? 'The download could not be started.',
      });
    } finally {
      setSubmitting(false);
    }
  }, [
    activeSelection,
    analysis,
    audioBitrate,
    audioContainer,
    downloadBusy,
    push,
    selectionSummary,
    start,
    tab,
    videoContainer,
  ]);

  const handleCancel = useCallback(
    async (id: string) => {
      setCancelling(true);
      try {
        await cancel(id);
        push({ variant: 'info', title: 'Download cancelled' });
      } catch (caught) {
        push({
          variant: 'error',
          title: 'Could not cancel the download',
          description: caught instanceof ApiError ? caught.message : undefined,
        });
      } finally {
        setCancelling(false);
      }
    },
    [cancel, push],
  );

  const handleRetry = useCallback(
    async (id: string) => {
      const request = lastRequest.current;
      forget(id);
      if (!request) return;
      try {
        const created = await start(request);
        setJobId(created.download_id);
      } catch (caught) {
        push({
          variant: 'error',
          title: 'Retry failed',
          description: caught instanceof ApiError ? caught.message : undefined,
        });
      }
    },
    [forget, push, start],
  );

  // ----------------------------------------------------------------- playlist
  const isPlaylist = analysis?.type === 'playlist';
  const playlistOptions = analysis?.options;
  const playlistContainerChoices =
    playlistMediaType === 'audio'
      ? (playlistOptions?.audio_containers ?? ['original'])
      : (playlistOptions?.video_containers ?? ['original']);
  const showPlaylistBitrates =
    playlistMediaType === 'audio' &&
    Boolean(playlistOptions?.ffmpeg_available) &&
    playlistContainer !== 'original' &&
    (playlistOptions?.audio_bitrates.length ?? 0) > 0;

  const togglePlaylistEntry = useCallback((index: number) => {
    setPlaylistSelection((current) => {
      const next = new Set(current);
      if (next.has(index)) {
        next.delete(index);
      } else {
        next.add(index);
      }
      return next;
    });
  }, []);

  const activePlaylist = playlistJobId
    ? playlists.find((item) => item.playlist_id === playlistJobId)
    : undefined;
  const playlistActive = activePlaylist ? isActiveStatus(activePlaylist.status) : false;
  const playlistBusy = submittingPlaylist || playlistActive;

  const handlePlaylistDownload = useCallback(
    async (all: boolean) => {
      if (!analysis || analysis.type !== 'playlist' || playlistBusy) return;

      const indexes = [...playlistSelection].sort((a, b) => a - b);
      if (!all && indexes.length === 0) {
        // Never silently download one track, and never silently download all.
        setError({
          code: 'INVALID_URL',
          message: 'Select at least one track, or choose to download the entire playlist.',
        });
        return;
      }

      const payload: PlaylistDownloadRequest = {
        url: analysis.url,
        entry_indexes: all ? [] : indexes,
        all_entries: all,
        media_type: playlistMediaType,
        output_format: playlistContainer,
        audio_bitrate:
          playlistMediaType === 'audio' && playlistContainer !== 'original'
            ? playlistBitrate
            : null,
        quality_label: null,
        format_id: null,
      };

      setSubmittingPlaylist(true);
      setError(null);
      try {
        const created = await startPlaylist(payload);
        setPlaylistJobId(created.playlist_id);
        push({
          variant: 'info',
          title: 'Playlist queued',
          description: `${created.total_count} track${created.total_count === 1 ? '' : 's'} queued.`,
        });
      } catch (caught) {
        const apiError = caught instanceof ApiError ? caught : null;
        setError({
          code: apiError?.code,
          message: apiError?.message ?? 'The playlist download could not be started.',
        });
      } finally {
        setSubmittingPlaylist(false);
      }
    },
    [
      analysis,
      playlistBitrate,
      playlistBusy,
      playlistContainer,
      playlistMediaType,
      playlistSelection,
      push,
      startPlaylist,
    ],
  );

  const handlePlaylistCancel = useCallback(
    async (id: string) => {
      setCancelling(true);
      try {
        await cancelPlaylist(id);
        push({ variant: 'info', title: 'Playlist cancelled' });
      } catch (caught) {
        push({
          variant: 'error',
          title: 'Could not cancel the playlist',
          description: caught instanceof ApiError ? caught.message : undefined,
        });
      } finally {
        setCancelling(false);
      }
    },
    [cancelPlaylist, push],
  );

  const recentPlaylists = useMemo(() => playlists.slice(0, 4), [playlists]);

  const recentTorrents = useMemo(() => torrents.slice(0, 4), [torrents]);

  const recentJobs = useMemo(
    () => Object.values(jobsById).slice(0, 4),
    [jobsById],
  );

  const handleTorrentPause = useCallback(
    async (id: string) => {
      setTorrentBusy(true);
      try {
        await pauseTorrent(id);
      } catch (caught) {
        push({
          variant: 'error',
          title: 'Could not pause the torrent',
          description: caught instanceof ApiError ? caught.message : undefined,
        });
      } finally {
        setTorrentBusy(false);
      }
    },
    [pauseTorrent, push],
  );

  const handleTorrentResume = useCallback(
    async (id: string) => {
      setTorrentBusy(true);
      try {
        await resumeTorrent(id);
      } catch (caught) {
        push({
          variant: 'error',
          title: 'Could not resume the torrent',
          description: caught instanceof ApiError ? caught.message : undefined,
        });
      } finally {
        setTorrentBusy(false);
      }
    },
    [push, resumeTorrent],
  );

  const handleTorrentCancel = useCallback(
    async (id: string) => {
      setTorrentBusy(true);
      try {
        await cancelTorrent(id);
        push({ variant: 'info', title: 'Torrent cancelled' });
      } catch (caught) {
        push({
          variant: 'error',
          title: 'Could not cancel the torrent',
          description: caught instanceof ApiError ? caught.message : undefined,
        });
      } finally {
        setTorrentBusy(false);
      }
    },
    [cancelTorrent, push],
  );

  // --------------------------------------------------------------------- view
  return (
    <div className="space-y-6">
      <ServiceStatus health={health} error={healthError} onRetry={onHealthRetry} />

      <section className="glass-panel animate-fade-up p-6 sm:p-8" aria-labelledby="hero-heading">
        <div className="mx-auto max-w-3xl text-center">
          <span className="badge-brand mx-auto mb-4 w-fit">
            <Sparkles className="size-3" aria-hidden />
            Real downloads, real progress
          </span>
          <h1 id="hero-heading" className="text-3xl font-bold tracking-tight sm:text-4xl">
            Download Video &amp; Audio
          </h1>
          <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-slate-400 sm:text-base">
            Paste a public media URL and choose your preferred format.
          </p>
        </div>

        <div className="mx-auto mt-7 flex max-w-3xl flex-col gap-3 sm:flex-row">
          <div className="flex-1">
            <UrlInput
              value={url}
              onChange={setUrl}
              onSubmit={() => {
                void handleAnalyze();
              }}
              disabled={analyzing}
              inputRef={inputRef}
              describedBy="url-help"
            />
          </div>
          <AnalyzeButton
            onClick={() => {
              void handleAnalyze();
            }}
            loading={analyzing}
            disabled={!url.trim()}
          />
        </div>

        <p id="url-help" className="mx-auto mt-3 flex max-w-3xl items-start justify-center gap-2 text-center text-xs leading-relaxed text-slate-500">
          <Lock className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          Supported public sources vary by platform. DRM-protected and private content is not
          supported.
        </p>
      </section>

      {error ? <ErrorMessage code={error.code} message={error.message} hint={error.hint} /> : null}

      {analyzing ? (
        <section className="glass-panel p-5">
          <LoadingState label="Reading metadata and available formats…" />
        </section>
      ) : null}

      {analysis && !analyzing ? (
        <>
          <MediaPreview analysis={analysis} />

          {isPlaylist ? (
            <>
              <PlaylistPanel
                analysis={analysis}
                selected={playlistSelection}
                onToggle={togglePlaylistEntry}
                onSelectAll={() =>
                  setPlaylistSelection(new Set(analysis.entries.map((entry) => entry.index)))
                }
                onDeselectAll={() => setPlaylistSelection(new Set())}
                disabled={playlistBusy}
              />

              <section className="glass-panel p-5" aria-labelledby="playlist-action-heading">
                <h2
                  id="playlist-action-heading"
                  className="mb-4 text-sm font-semibold tracking-wide text-white uppercase"
                >
                  Playlist output
                </h2>

                <div
                  role="tablist"
                  aria-label="Playlist media type"
                  className="mb-4 inline-flex rounded-xl border border-white/10 bg-white/[0.04] p-1"
                >
                  {(['audio', 'video'] as MediaKind[]).map((kind) => {
                    const selected = playlistMediaType === kind;
                    return (
                      <button
                        key={kind}
                        type="button"
                        role="tab"
                        aria-selected={selected}
                        disabled={playlistBusy}
                        onClick={() => {
                          setPlaylistMediaType(kind);
                          const containers =
                            kind === 'audio'
                              ? analysis.options.audio_containers
                              : analysis.options.video_containers;
                          const preferred = kind === 'audio' ? 'mp3' : 'mp4';
                          setPlaylistContainer(
                            containers.includes(preferred) ? preferred : containers[0] ?? 'original',
                          );
                        }}
                        className={[
                          'rounded-lg px-3.5 py-1.5 text-sm font-medium transition-colors',
                          selected ? 'bg-brand-500 text-white' : 'text-slate-300 hover:text-white',
                          playlistBusy ? 'cursor-not-allowed opacity-60' : '',
                        ].join(' ')}
                      >
                        {kind === 'audio' ? 'Audio (MP3/M4A)' : 'Video'}
                      </button>
                    );
                  })}
                </div>

                <OptionChips
                  name="playlist-container"
                  legend="Output format"
                  options={playlistContainerChoices}
                  value={playlistContainer}
                  onChange={setPlaylistContainer}
                  disabled={playlistBusy}
                  hint="Every track is converted to this format as it finishes."
                />

                {showPlaylistBitrates ? (
                  <div className="mt-4">
                    <p className="mb-2 text-xs font-semibold tracking-wide text-slate-400 uppercase">
                      Bitrate
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {playlistOptions?.audio_bitrates.map((value) => (
                        <button
                          key={value}
                          type="button"
                          disabled={playlistBusy}
                          onClick={() => setPlaylistBitrate(value)}
                          className={[
                            'rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors',
                            value === playlistBitrate
                              ? 'border-brand-400/70 bg-brand-500/18 text-brand-200'
                              : 'border-white/12 bg-white/[0.04] text-slate-300 hover:border-white/25 hover:text-white',
                          ].join(' ')}
                        >
                          {value} kbps
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div className="mt-5 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      void handlePlaylistDownload(false);
                    }}
                    disabled={playlistBusy || playlistSelection.size === 0}
                    className="btn-primary"
                  >
                    <ListMusic className="size-4" aria-hidden />
                    {submittingPlaylist
                      ? 'Starting…'
                      : `Download selected (${playlistSelection.size})`}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      void handlePlaylistDownload(true);
                    }}
                    disabled={playlistBusy}
                    className="btn-secondary"
                  >
                    Download entire playlist
                  </button>
                </div>

                <p className="mt-3 text-xs text-slate-500">
                  Each track is saved as a separate, numbered file (01 - Track Name.mp3). Nothing is
                  downloaded until you choose.
                </p>
              </section>
            </>
          ) : null}

          {!isPlaylist ? (
            <>
          <FormatSelector
            formats={analysis.formats}
            options={analysis.options}
            tab={tab}
            onTabChange={setTab}
            selectedVideoId={selectedVideoId}
            selectedAudioId={selectedAudioId}
            onSelectVideo={(format) => setSelectedVideoId(format.format_id)}
            onSelectAudio={(format) => setSelectedAudioId(format.format_id)}
            videoContainer={videoContainer}
            onVideoContainerChange={setVideoContainer}
            audioContainer={audioContainer}
            onAudioContainerChange={setAudioContainer}
            audioBitrate={audioBitrate}
            onAudioBitrateChange={setAudioBitrate}
            disabled={jobActive}
          />

          <section className="glass-panel p-5" aria-labelledby="action-heading">
            <h2 id="action-heading" className="mb-4 text-sm font-semibold tracking-wide text-white uppercase">
              Start the download
            </h2>
            <DownloadButton
              onClick={() => {
                void handleDownload();
              }}
              disabled={!activeSelection || jobActive}
              loading={submitting}
              summary={selectionSummary}
            />
            {activeSelection?.filesize ? (
              <p className="mt-2 text-xs text-slate-500">
                Estimated size: {formatBytes(activeSelection.filesize)}
                {analysis.formats.length > 0 ? ' · actual size is reported while downloading' : ''}
              </p>
            ) : (
              <p className="mt-2 text-xs text-slate-500">
                The exact size is reported live by the transfer, since some sources do not publish it.
              </p>
            )}

            <p className="mt-4 flex items-start gap-2 text-[11px] leading-relaxed text-slate-500">
              <Ban className="mt-0.5 size-3.5 shrink-0" aria-hidden />
              MediaFetch never bypasses DRM, logins, paywalls or any other access control. If a source
              cannot be downloaded, an explanation is shown instead.
            </p>
          </section>
            </>
          ) : null}
        </>
      ) : null}

      {/* Torrent workflow: a parallel entry point, independent of media downloads. */}
      <TorrentPanel />

      {recentPlaylists.length > 0 ? (
        <section className="space-y-3" aria-labelledby="playlist-jobs-heading">
          <h2
            id="playlist-jobs-heading"
            className="text-sm font-semibold tracking-wide text-white uppercase"
          >
            Playlists in this session
          </h2>
          {recentPlaylists.map((item) => (
            <PlaylistCard
              key={item.playlist_id}
              playlist={item}
              onCancel={(id) => {
                void handlePlaylistCancel(id);
              }}
              onDismiss={forgetPlaylist}
              cancelling={cancelling}
            />
          ))}
        </section>
      ) : null}

      {recentTorrents.length > 0 ? (
        <section className="space-y-3" aria-labelledby="torrent-jobs-heading">
          <h2
            id="torrent-jobs-heading"
            className="text-sm font-semibold tracking-wide text-white uppercase"
          >
            Torrents in this session
          </h2>
          {recentTorrents.map((item) => (
            <TorrentCard
              key={item.download_id}
              torrent={item}
              onPause={(id) => {
                void handleTorrentPause(id);
              }}
              onResume={(id) => {
                void handleTorrentResume(id);
              }}
              onCancel={(id) => {
                void handleTorrentCancel(id);
              }}
              onDismiss={forgetTorrent}
              busy={torrentBusy}
            />
          ))}
        </section>
      ) : null}

      {recentJobs.length > 0 ? (
        <section className="space-y-3" aria-labelledby="current-heading">
          <h2 id="current-heading" className="text-sm font-semibold tracking-wide text-white uppercase">
            Downloads in this session
          </h2>
          {recentJobs.map((item) => (
            <DownloadCard
              key={item.download_id}
              job={item}
              onCancel={(id) => {
                void handleCancel(id);
              }}
              onDismiss={forget}
              onRetry={(target) => {
                void handleRetry(target.download_id);
              }}
              cancelling={cancelling}
            />
          ))}
        </section>
      ) : null}

      {!analysis && !analyzing && recentJobs.length === 0 ? (
        <section className="glass-panel p-6">
          <div className="mx-auto flex max-w-2xl flex-col items-center gap-3 text-center">
            <PlayCircle className="size-7 text-brand-300/70" aria-hidden />
            <p className="text-sm text-slate-300">
              Paste a link and press <span className="font-semibold text-white">Analyze</span> to see
              the media preview and every format the source really offers.
            </p>
            <p className="text-xs text-slate-500">
              Direct file links (MP4, WebM, MKV, MP3, M4A, WAV, OGG, FLAC and more) are detected and
              streamed over plain HTTP.
            </p>
          </div>
        </section>
      ) : null}
    </div>
  );
}

export default HomePage;

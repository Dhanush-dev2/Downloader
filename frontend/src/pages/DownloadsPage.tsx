import { Download } from 'lucide-react';
import { useCallback, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import DownloadCard from '../components/DownloadCard';
import DownloadHistory from '../components/DownloadHistory';
import EmptyState from '../components/EmptyState';
import PlaylistCard from '../components/PlaylistCard';
import TorrentCard from '../components/TorrentCard';
import { useDownloads } from '../context/DownloadContext';
import { useToast } from '../hooks/useToast';
import { ApiError } from '../services/api';
import type { HistoryItem } from '../types';
import { isActiveStatus } from '../types';

export function DownloadsPage() {
  const navigate = useNavigate();
  const { push } = useToast();
  const {
    jobs,
    playlists,
    torrents,
    history,
    historyLoading,
    historyError,
    refreshHistory,
    clearHistory,
    cancel,
    forget,
    cancelPlaylist,
    forgetPlaylist,
    pauseTorrent,
    resumeTorrent,
    cancelTorrent,
    forgetTorrent,
  } = useDownloads();
  const [cancelling, setCancelling] = useState(false);
  const [torrentBusy, setTorrentBusy] = useState(false);

  const activeJobs = useMemo(() => jobs.filter((job) => isActiveStatus(job.status)), [jobs]);
  const finishedJobs = useMemo(() => jobs.filter((job) => !isActiveStatus(job.status)), [jobs]);
  const activePlaylists = useMemo(
    () => playlists.filter((playlist) => isActiveStatus(playlist.status)),
    [playlists],
  );
  const finishedPlaylists = useMemo(
    () => playlists.filter((playlist) => !isActiveStatus(playlist.status)),
    [playlists],
  );
  const activeTorrents = useMemo(
    () => torrents.filter((torrent) => isActiveStatus(torrent.status)),
    [torrents],
  );
  const finishedTorrents = useMemo(
    () => torrents.filter((torrent) => !isActiveStatus(torrent.status)),
    [torrents],
  );

  const handleCancel = useCallback(
    async (id: string) => {
      setCancelling(true);
      try {
        await cancel(id);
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

  const handleCancelPlaylist = useCallback(
    async (id: string) => {
      setCancelling(true);
      try {
        await cancelPlaylist(id);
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

  const handleRetry = useCallback(
    (id: string) => {
      // The exact source URL lives on the Home page, so a retry restarts there
      // with a fresh analysis rather than guessing at stale format ids.
      forget(id);
      push({
        variant: 'info',
        title: 'Re-analyse to download again',
        description: 'Paste the URL on the Home page so the format list is current.',
      });
      navigate('/');
    },
    [forget, navigate, push],
  );

  const handleClear = useCallback(async () => {
    try {
      await clearHistory();
      push({ variant: 'success', title: 'History cleared' });
    } catch (caught) {
      push({
        variant: 'error',
        title: 'Could not clear the history',
        description: caught instanceof ApiError ? caught.message : undefined,
      });
    }
  }, [clearHistory, push]);

  const handleOpen = useCallback(
    (item: HistoryItem) => {
      if (isActiveStatus(item.status)) {
        push({
          variant: 'info',
          title: 'Still working',
          description: `${item.title} is currently ${item.status}.`,
        });
        return;
      }
      push({
        variant: 'warning',
        title: 'File no longer available',
        description:
          'Temporary files are deleted after the retention window. Run the download again to get a fresh copy.',
      });
      void refreshHistory();
    },
    [push, refreshHistory],
  );

  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-bold tracking-tight">Downloads</h1>
        <p className="text-sm text-slate-400">
          Live progress for downloads started in this browser, plus everything this server has
          handled.
        </p>
      </header>

      <section className="space-y-3" aria-labelledby="active-heading">
        <h2 id="active-heading" className="text-sm font-semibold tracking-wide text-white uppercase">
          Active {activeJobs.length > 0 ? <span className="text-slate-500">({activeJobs.length})</span> : null}
        </h2>

        {activeJobs.length === 0 && activePlaylists.length === 0 && activeTorrents.length === 0 ? (
          <EmptyState
            icon={Download}
            title="Nothing downloading right now"
            description="Downloads started from the Home page appear here with real progress reported by the download engine."
          />
        ) : (
          <>
            {activePlaylists.map((playlist) => (
              <PlaylistCard
                key={playlist.playlist_id}
                playlist={playlist}
                onCancel={(id) => {
                  void handleCancelPlaylist(id);
                }}
                onDismiss={forgetPlaylist}
                cancelling={cancelling}
              />
            ))}
            {activeTorrents.map((torrent) => (
              <TorrentCard
                key={torrent.download_id}
                torrent={torrent}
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
            {activeJobs.map((job) => (
              <DownloadCard
                key={job.download_id}
                job={job}
                onCancel={(id) => {
                  void handleCancel(id);
                }}
                onDismiss={forget}
                cancelling={cancelling}
              />
            ))}
          </>
        )}
      </section>

      {finishedTorrents.length > 0 ? (
        <section className="space-y-3" aria-labelledby="finished-torrents-heading">
          <h2
            id="finished-torrents-heading"
            className="text-sm font-semibold tracking-wide text-white uppercase"
          >
            Finished torrents
          </h2>
          {finishedTorrents.map((torrent) => (
            <TorrentCard
              key={torrent.download_id}
              torrent={torrent}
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

      {finishedPlaylists.length > 0 ? (
        <section className="space-y-3" aria-labelledby="finished-playlists-heading">
          <h2
            id="finished-playlists-heading"
            className="text-sm font-semibold tracking-wide text-white uppercase"
          >
            Finished playlists
          </h2>
          {finishedPlaylists.map((playlist) => (
            <PlaylistCard
              key={playlist.playlist_id}
              playlist={playlist}
              onCancel={(id) => {
                void handleCancelPlaylist(id);
              }}
              onDismiss={forgetPlaylist}
              cancelling={cancelling}
            />
          ))}
        </section>
      ) : null}

      {finishedJobs.length > 0 ? (
        <section className="space-y-3" aria-labelledby="finished-heading">
          <h2 id="finished-heading" className="text-sm font-semibold tracking-wide text-white uppercase">
            Finished in this session
          </h2>
          {finishedJobs.map((job) => (
            <DownloadCard
              key={job.download_id}
              job={job}
              onCancel={(id) => {
                void handleCancel(id);
              }}
              onDismiss={forget}
              onRetry={(target) => handleRetry(target.download_id)}
            />
          ))}
        </section>
      ) : null}

      <DownloadHistory
        items={history}
        loading={historyLoading}
        error={historyError}
        onRefresh={() => {
          void refreshHistory();
        }}
        onClear={() => {
          void handleClear();
        }}
        onOpenDownload={handleOpen}
      />
    </div>
  );
}

export default DownloadsPage;

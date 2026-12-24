/**
 * Session-wide download tracking.
 *
 * One provider owns every job the user started in this browser:
 *  - single downloads and playlist downloads are polled from the real status
 *    endpoints while they are active,
 *  - job ids are persisted so a page reload keeps tracking,
 *  - the server-side history is refreshed whenever something finishes.
 *
 * A playlist is a parent job, so it is tracked separately from its per-track
 * child jobs and only the parent is shown in the UI.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';

import { api, ApiError } from '../services/api';
import {
  isActiveStatus,
  type DownloadRequest,
  type HistoryItem,
  type JobStatusResponse,
  type PlaylistDownloadRequest,
  type PlaylistStatusResponse,
  type TorrentDownloadRequest,
  type TorrentStatusResponse,
} from '../types';

const STORAGE_KEY = 'mediafetch.trackedJobs.v1';
const PLAYLIST_STORAGE_KEY = 'mediafetch.trackedPlaylists.v1';
const TORRENT_STORAGE_KEY = 'mediafetch.trackedTorrents.v1';
const POLL_INTERVAL_MS = 700;
const MAX_TRACKED = 25;

function readStoredIds(key: string): string[] {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((value): value is string => typeof value === 'string').slice(0, MAX_TRACKED);
  } catch {
    return [];
  }
}

function writeStoredIds(key: string, ids: string[]): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(ids.slice(0, MAX_TRACKED)));
  } catch {
    /* storage disabled (private mode) - tracking simply does not survive reloads */
  }
}

interface DownloadContextValue {
  /** Tracked single jobs, newest first. */
  jobs: JobStatusResponse[];
  jobsById: Record<string, JobStatusResponse>;
  getJob: (id: string) => JobStatusResponse | undefined;
  /** Tracked playlist jobs, newest first. */
  playlists: PlaylistStatusResponse[];
  playlistsById: Record<string, PlaylistStatusResponse>;
  /** Tracked torrent jobs, newest first. Kept separate from media jobs. */
  torrents: TorrentStatusResponse[];
  torrentsById: Record<string, TorrentStatusResponse>;
  getTorrent: (id: string) => TorrentStatusResponse | undefined;
  startTorrentMagnet: (payload: TorrentDownloadRequest) => Promise<TorrentStatusResponse>;
  startTorrentFile: (file: File, fileIndexes: number[]) => Promise<TorrentStatusResponse>;
  pauseTorrent: (id: string) => Promise<void>;
  resumeTorrent: (id: string) => Promise<void>;
  cancelTorrent: (id: string) => Promise<void>;
  forgetTorrent: (id: string) => void;
  history: HistoryItem[];
  historyLoading: boolean;
  historyError: string | null;
  activeCount: number;
  start: (payload: DownloadRequest) => Promise<JobStatusResponse>;
  cancel: (id: string) => Promise<void>;
  forget: (id: string) => void;
  startPlaylist: (payload: PlaylistDownloadRequest) => Promise<PlaylistStatusResponse>;
  cancelPlaylist: (id: string) => Promise<void>;
  forgetPlaylist: (id: string) => void;
  refreshHistory: () => Promise<void>;
  clearHistory: () => Promise<void>;
}

const DownloadContext = createContext<DownloadContextValue | null>(null);

export function DownloadProvider({ children }: { children: ReactNode }) {
  const [order, setOrder] = useState<string[]>(() => readStoredIds(STORAGE_KEY));
  const [jobsById, setJobsById] = useState<Record<string, JobStatusResponse>>({});
  const [playlistOrder, setPlaylistOrder] = useState<string[]>(() =>
    readStoredIds(PLAYLIST_STORAGE_KEY),
  );
  const [playlistsById, setPlaylistsById] = useState<Record<string, PlaylistStatusResponse>>({});
  const [torrentOrder, setTorrentOrder] = useState<string[]>(() => readStoredIds(TORRENT_STORAGE_KEY));
  const [torrentsById, setTorrentsById] = useState<Record<string, TorrentStatusResponse>>({});
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const orderRef = useRef(order);
  const playlistOrderRef = useRef(playlistOrder);
  const jobsRef = useRef(jobsById);
  const torrentOrderRef = useRef(torrentOrder);
  const torrentsRef = useRef(torrentsById);

  useEffect(() => {
    orderRef.current = order;
    writeStoredIds(STORAGE_KEY, order);
  }, [order]);

  useEffect(() => {
    playlistOrderRef.current = playlistOrder;
    writeStoredIds(PLAYLIST_STORAGE_KEY, playlistOrder);
  }, [playlistOrder]);

  useEffect(() => {
    jobsRef.current = jobsById;
  }, [jobsById]);

  useEffect(() => {
    torrentOrderRef.current = torrentOrder;
    writeStoredIds(TORRENT_STORAGE_KEY, torrentOrder);
  }, [torrentOrder]);

  useEffect(() => {
    torrentsRef.current = torrentsById;
  }, [torrentsById]);

  const storeJob = useCallback((job: JobStatusResponse) => {
    setJobsById((current) => ({ ...current, [job.download_id]: job }));
  }, []);

  const storePlaylist = useCallback((playlist: PlaylistStatusResponse) => {
    setPlaylistsById((current) => ({ ...current, [playlist.playlist_id]: playlist }));
  }, []);

  const storeTorrent = useCallback((torrent: TorrentStatusResponse) => {
    setTorrentsById((current) => ({ ...current, [torrent.download_id]: torrent }));
  }, []);

  const forget = useCallback((id: string) => {
    setOrder((current) => current.filter((value) => value !== id));
    setJobsById((current) => {
      if (!(id in current)) return current;
      const next = { ...current };
      delete next[id];
      return next;
    });
  }, []);

  const forgetPlaylist = useCallback((id: string) => {
    setPlaylistOrder((current) => current.filter((value) => value !== id));
    setPlaylistsById((current) => {
      if (!(id in current)) return current;
      const next = { ...current };
      delete next[id];
      return next;
    });
  }, []);

  const forgetTorrent = useCallback((id: string) => {
    setTorrentOrder((current) => current.filter((value) => value !== id));
    setTorrentsById((current) => {
      if (!(id in current)) return current;
      const next = { ...current };
      delete next[id];
      return next;
    });
  }, []);

  const refreshHistory = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const response = await api.history();
      setHistory(response.items);
      setHistoryError(null);
    } catch (error) {
      setHistoryError(error instanceof ApiError ? error.message : 'Could not load the history.');
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const clearHistory = useCallback(async () => {
    const response = await api.clearHistory();
    setHistory(response.items);
    // Drop finished jobs; keep anything still running (or not yet fetched).
    setOrder((current) =>
      current.filter((id) => {
        const job = jobsRef.current[id];
        return !job || isActiveStatus(job.status);
      }),
    );
  }, []);

  const start = useCallback<DownloadContextValue['start']>(
    async (payload) => {
      const created = await api.startDownload(payload);
      setOrder((current) => [created.download_id, ...current.filter((id) => id !== created.download_id)].slice(0, MAX_TRACKED));
      const status = await api.jobStatus(created.download_id);
      storeJob(status);
      void refreshHistory();
      return status;
    },
    [refreshHistory, storeJob],
  );

  const cancel = useCallback<DownloadContextValue['cancel']>(
    async (id) => {
      const cancelled = await api.cancelJob(id);
      storeJob(cancelled);
      void refreshHistory();
    },
    [refreshHistory, storeJob],
  );

  const startPlaylist = useCallback<DownloadContextValue['startPlaylist']>(
    async (payload) => {
      const created = await api.startPlaylist(payload);
      setPlaylistOrder((current) =>
        [created.playlist_id, ...current.filter((id) => id !== created.playlist_id)].slice(0, MAX_TRACKED),
      );
      const status = await api.playlistStatus(created.playlist_id);
      storePlaylist(status);
      void refreshHistory();
      return status;
    },
    [refreshHistory, storePlaylist],
  );

  const cancelPlaylist = useCallback<DownloadContextValue['cancelPlaylist']>(
    async (id) => {
      const cancelled = await api.cancelPlaylist(id);
      storePlaylist(cancelled);
      void refreshHistory();
    },
    [refreshHistory, storePlaylist],
  );

  const startTorrentMagnet = useCallback<DownloadContextValue['startTorrentMagnet']>(
    async (payload) => {
      const created = await api.startTorrent(payload);
      setTorrentOrder((current) =>
        [created.download_id, ...current.filter((id) => id !== created.download_id)].slice(0, MAX_TRACKED),
      );
      const status = await api.torrentStatus(created.download_id);
      storeTorrent(status);
      void refreshHistory();
      return status;
    },
    [refreshHistory, storeTorrent],
  );

  const startTorrentFile = useCallback<DownloadContextValue['startTorrentFile']>(
    async (file, fileIndexes) => {
      const created = await api.startTorrentFile(file, fileIndexes);
      setTorrentOrder((current) =>
        [created.download_id, ...current.filter((id) => id !== created.download_id)].slice(0, MAX_TRACKED),
      );
      const status = await api.torrentStatus(created.download_id);
      storeTorrent(status);
      void refreshHistory();
      return status;
    },
    [refreshHistory, storeTorrent],
  );

  const pauseTorrent = useCallback<DownloadContextValue['pauseTorrent']>(
    async (id) => {
      storeTorrent(await api.pauseTorrent(id));
    },
    [storeTorrent],
  );

  const resumeTorrent = useCallback<DownloadContextValue['resumeTorrent']>(
    async (id) => {
      storeTorrent(await api.resumeTorrent(id));
    },
    [storeTorrent],
  );

  const cancelTorrent = useCallback<DownloadContextValue['cancelTorrent']>(
    async (id) => {
      storeTorrent(await api.cancelTorrent(id));
      void refreshHistory();
    },
    [refreshHistory, storeTorrent],
  );

  // ---- restore tracked jobs after a reload ------------------------------
  useEffect(() => {
    const ids = orderRef.current;
    const playlistIds = playlistOrderRef.current;
    if (ids.length === 0 && playlistIds.length === 0) return;

    let cancelled = false;
    void (async () => {
      await Promise.all([
        ...ids.map(async (id) => {
          try {
            const status = await api.jobStatus(id);
            if (!cancelled) storeJob(status);
          } catch (error) {
            // A 404 means the server restarted and forgot the job.
            if (error instanceof ApiError && error.status === 404) {
              if (!cancelled) forget(id);
            }
          }
        }),
        ...playlistIds.map(async (id) => {
          try {
            const status = await api.playlistStatus(id);
            if (!cancelled) storePlaylist(status);
          } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
              if (!cancelled) forgetPlaylist(id);
            }
          }
        }),
      ]);
    })();

    return () => {
      cancelled = true;
    };
  }, [forget, forgetPlaylist, storeJob, storePlaylist]);

  const activeIds = useMemo(
    () => order.filter((id) => {
      const job = jobsById[id];
      return job ? isActiveStatus(job.status) : false;
    }),
    [order, jobsById],
  );
  const activeKey = activeIds.join(',');

  const activePlaylistIds = useMemo(
    () => playlistOrder.filter((id) => {
      const playlist = playlistsById[id];
      return playlist ? isActiveStatus(playlist.status) : false;
    }),
    [playlistOrder, playlistsById],
  );
  const activePlaylistKey = activePlaylistIds.join(',');

  // ---- polling ----------------------------------------------------------
  useEffect(() => {
    if (!activeKey) return;

    let cancelled = false;
    const ids = activeKey.split(',');

    const tick = async () => {
      const results = await Promise.all(
        ids.map(async (id) => {
          try {
            return await api.jobStatus(id);
          } catch (error) {
            if (error instanceof ApiError && error.status === 404) return null;
            return undefined;
          }
        }),
      );

      if (cancelled) return;

      let finishedSomething = false;
      setJobsById((current) => {
        const next = { ...current };
        for (const job of results) {
          if (!job) continue;
          const previous = current[job.download_id];
          next[job.download_id] = job;
          if (previous && isActiveStatus(previous.status) && !isActiveStatus(job.status)) {
            finishedSomething = true;
          }
        }
        return next;
      });

      for (let index = 0; index < results.length; index += 1) {
        if (results[index] === null) forget(ids[index]);
      }

      if (finishedSomething) void refreshHistory();
    };

    void tick();
    const timer = window.setInterval(() => {
      void tick();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeKey, forget, refreshHistory]);

  // ---- playlist polling -------------------------------------------------
  useEffect(() => {
    if (!activePlaylistKey) return;

    let cancelled = false;
    const ids = activePlaylistKey.split(',');

    const tick = async () => {
      const results = await Promise.all(
        ids.map(async (id) => {
          try {
            return await api.playlistStatus(id);
          } catch (error) {
            if (error instanceof ApiError && error.status === 404) return null;
            return undefined;
          }
        }),
      );

      if (cancelled) return;

      let finishedSomething = false;
      setPlaylistsById((current) => {
        const next = { ...current };
        for (const playlist of results) {
          if (!playlist) continue;
          const previous = current[playlist.playlist_id];
          next[playlist.playlist_id] = playlist;
          if (previous && isActiveStatus(previous.status) && !isActiveStatus(playlist.status)) {
            finishedSomething = true;
          }
        }
        return next;
      });

      for (let index = 0; index < results.length; index += 1) {
        if (results[index] === null) forgetPlaylist(ids[index]);
      }

      if (finishedSomething) void refreshHistory();
    };

    void tick();
    const timer = window.setInterval(() => {
      void tick();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activePlaylistKey, forgetPlaylist, refreshHistory]);

  // ---- restore tracked torrents after a reload -------------------------
  useEffect(() => {
    const ids = torrentOrderRef.current;
    if (ids.length === 0) return;

    let cancelled = false;
    void (async () => {
      await Promise.all(
        ids.map(async (id) => {
          try {
            const status = await api.torrentStatus(id);
            if (!cancelled) storeTorrent(status);
          } catch (error) {
            // A 404 means the server restarted and forgot the torrent.
            if (error instanceof ApiError && error.status === 404) {
              if (!cancelled) forgetTorrent(id);
            }
          }
        }),
      );
    })();

    return () => {
      cancelled = true;
    };
  }, [forgetTorrent, storeTorrent]);

  const activeTorrentIds = useMemo(
    () =>
      torrentOrder.filter((id) => {
        const torrent = torrentsById[id];
        return torrent ? isActiveStatus(torrent.status) : false;
      }),
    [torrentOrder, torrentsById],
  );
  const activeTorrentKey = activeTorrentIds.join(',');

  // ---- torrent polling --------------------------------------------------
  useEffect(() => {
    if (!activeTorrentKey) return;

    let cancelled = false;
    const ids = activeTorrentKey.split(',');

    const tick = async () => {
      const results = await Promise.all(
        ids.map(async (id) => {
          try {
            return await api.torrentStatus(id);
          } catch (error) {
            if (error instanceof ApiError && error.status === 404) return null;
            return undefined;
          }
        }),
      );

      if (cancelled) return;

      let finishedSomething = false;
      setTorrentsById((current) => {
        const next = { ...current };
        for (const torrent of results) {
          if (!torrent) continue;
          const previous = current[torrent.download_id];
          next[torrent.download_id] = torrent;
          if (previous && isActiveStatus(previous.status) && !isActiveStatus(torrent.status)) {
            finishedSomething = true;
          }
        }
        return next;
      });

      for (let index = 0; index < results.length; index += 1) {
        if (results[index] === null) forgetTorrent(ids[index]);
      }

      if (finishedSomething) void refreshHistory();
    };

    void tick();
    const timer = window.setInterval(() => {
      void tick();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeTorrentKey, forgetTorrent, refreshHistory]);

  // ---- history bootstrap ------------------------------------------------
  useEffect(() => {
    void refreshHistory();
  }, [refreshHistory]);

  const jobs = useMemo(
    () => order.map((id) => jobsById[id]).filter((job): job is JobStatusResponse => Boolean(job)),
    [order, jobsById],
  );

  const playlists = useMemo(
    () =>
      playlistOrder
        .map((id) => playlistsById[id])
        .filter((playlist): playlist is PlaylistStatusResponse => Boolean(playlist)),
    [playlistOrder, playlistsById],
  );

  const torrents = useMemo(
    () =>
      torrentOrder
        .map((id) => torrentsById[id])
        .filter((torrent): torrent is TorrentStatusResponse => Boolean(torrent)),
    [torrentOrder, torrentsById],
  );

  const getJob = useCallback((id: string) => jobsRef.current[id], []);

  const getTorrent = useCallback((id: string) => torrentsRef.current[id], []);

  const value = useMemo<DownloadContextValue>(
    () => ({
      jobs,
      jobsById,
      getJob,
      playlists,
      playlistsById,
      torrents,
      torrentsById,
      getTorrent,
      startTorrentMagnet,
      startTorrentFile,
      pauseTorrent,
      resumeTorrent,
      cancelTorrent,
      forgetTorrent,
      history,
      historyLoading,
      historyError,
      activeCount: activeIds.length + activePlaylistIds.length + activeTorrentIds.length,
      start,
      cancel,
      forget,
      startPlaylist,
      cancelPlaylist,
      forgetPlaylist,
      refreshHistory,
      clearHistory,
    }),
    [
      jobs,
      jobsById,
      getJob,
      playlists,
      playlistsById,
      torrents,
      torrentsById,
      getTorrent,
      startTorrentMagnet,
      startTorrentFile,
      pauseTorrent,
      resumeTorrent,
      cancelTorrent,
      forgetTorrent,
      history,
      historyLoading,
      historyError,
      activeIds.length,
      activePlaylistIds.length,
      activeTorrentIds.length,
      start,
      cancel,
      forget,
      startPlaylist,
      cancelPlaylist,
      forgetPlaylist,
      refreshHistory,
      clearHistory,
    ],
  );

  return <DownloadContext.Provider value={value}>{children}</DownloadContext.Provider>;
}

export function useDownloads(): DownloadContextValue {
  const context = useContext(DownloadContext);
  if (!context) {
    throw new Error('useDownloads must be used inside a <DownloadProvider>.');
  }
  return context;
}

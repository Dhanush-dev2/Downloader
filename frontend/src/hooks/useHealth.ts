import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../services/api';
import type { HealthResponse } from '../types';

const REFRESH_INTERVAL_MS = 30_000;

interface HealthState {
  health: HealthResponse | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

/** Polls `/api/health` so the UI can show which services are available. */
export function useHealth(): HealthState {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const response = await api.health();
      if (!mounted.current) return;
      setHealth(response);
      setError(null);
    } catch (caught) {
      if (!mounted.current) return;
      setError(caught instanceof ApiError ? caught.message : 'Cannot reach the API.');
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = window.setInterval(() => {
      void refresh();
    }, REFRESH_INTERVAL_MS);

    return () => {
      mounted.current = false;
      window.clearInterval(timer);
    };
  }, [refresh]);

  return { health, loading, error, refresh };
}

import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../services/api';
import type { SettingsResponse, SettingsUpdate } from '../types';

interface SettingsState {
  settings: SettingsResponse | null;
  loading: boolean;
  saving: boolean;
  error: string | null;
  reload: () => Promise<void>;
  update: (patch: SettingsUpdate) => Promise<boolean>;
}

/** Loads `/api/settings` and applies non-secret preference updates. */
export function useSettings(): SettingsState {
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const response = await api.getSettings();
      if (!mounted.current) return;
      setSettings(response);
      setError(null);
    } catch (caught) {
      if (!mounted.current) return;
      setError(caught instanceof ApiError ? caught.message : 'Could not load settings.');
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, []);

  const update = useCallback(async (patch: SettingsUpdate) => {
    setSaving(true);
    try {
      const response = await api.updateSettings(patch);
      if (mounted.current) {
        setSettings(response);
        setError(null);
      }
      return true;
    } catch (caught) {
      if (mounted.current) {
        setError(caught instanceof ApiError ? caught.message : 'Could not save settings.');
      }
      return false;
    } finally {
      if (mounted.current) setSaving(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  return { settings, loading, saving, error, reload, update };
}

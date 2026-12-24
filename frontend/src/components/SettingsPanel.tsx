import { Check, FolderCog, Gauge, HardDrive, Info, Save, Server, ShieldCheck } from 'lucide-react';
import { useEffect, useState } from 'react';

import { useToast } from '../hooks/useToast';
import type { SettingsResponse, SettingsUpdate } from '../types';
import { formatBytes } from '../utils/format';
import ErrorMessage from './ErrorMessage';
import LoadingState from './LoadingState';

interface SettingsPanelProps {
  settings: SettingsResponse | null;
  loading: boolean;
  saving: boolean;
  error: string | null;
  onUpdate: (patch: SettingsUpdate) => Promise<boolean>;
  onReload: () => void;
}

const VIDEO_OPTIONS = ['mp4', 'mkv', 'webm'];
const AUDIO_OPTIONS = ['mp3', 'm4a', 'opus', 'original'];
const QUALITY_OPTIONS = ['best', '1080p', '720p', '480p', '360p'];

function Row({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-white/6 py-2.5 last:border-b-0">
      <dt className="text-sm text-slate-400">{label}</dt>
      <dd className={`text-sm font-medium text-slate-100 ${mono ? 'font-mono text-xs break-all' : ''}`}>
        {value}
      </dd>
    </div>
  );
}

function Field({
  id,
  label,
  value,
  options,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  value: string;
  options: string[];
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-xs font-semibold tracking-wide text-slate-400 uppercase">
        {label}
      </label>
      <select
        id={id}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="input-field py-2.5! text-sm capitalize"
      >
        {options.map((option) => (
          <option key={option} value={option} className="bg-ink-900 capitalize">
            {option === 'original' ? 'Keep original' : option}
          </option>
        ))}
      </select>
    </div>
  );
}

export function SettingsPanel({
  settings,
  loading,
  saving,
  error,
  onUpdate,
  onReload,
}: SettingsPanelProps) {
  const { push } = useToast();
  const [draft, setDraft] = useState<SettingsUpdate>({});
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (!settings) return;
    setDraft({
      preferred_video_format: settings.preferred_video_format,
      preferred_audio_format: settings.preferred_audio_format,
      default_quality: settings.default_quality,
    });
  }, [settings]);

  useEffect(() => {
    if (!saved) return;
    const timer = window.setTimeout(() => setSaved(false), 2400);
    return () => window.clearTimeout(timer);
  }, [saved]);

  if (loading && !settings) {
    return <LoadingState variant="skeleton" rows={4} label="Loading settings" />;
  }

  if (!settings) {
    return (
      <ErrorMessage
        message={error ?? 'The settings could not be loaded.'}
        title="Settings unavailable"
        onRetry={onReload}
      />
    );
  }

  const dirty =
    draft.preferred_video_format !== settings.preferred_video_format ||
    draft.preferred_audio_format !== settings.preferred_audio_format ||
    draft.default_quality !== settings.default_quality;

  const handleSave = async () => {
    const ok = await onUpdate(draft);
    if (ok) {
      setSaved(true);
      push({ variant: 'success', title: 'Preferences saved' });
    } else {
      push({ variant: 'error', title: 'Could not save preferences', description: error ?? undefined });
    }
  };

  return (
    <div className="space-y-5">
      {error ? <ErrorMessage message={error} title="Settings problem" onRetry={onReload} /> : null}

      <section className="glass-panel p-5" aria-labelledby="prefs-heading">
        <header className="mb-4 flex items-center gap-3">
          <span className="flex size-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
            <Gauge className="size-4 text-brand-300" aria-hidden />
          </span>
          <div>
            <h2 id="prefs-heading" className="text-sm font-semibold text-white">
              Download preferences
            </h2>
            <p className="text-xs text-slate-400">Defaults offered when you analyse a new URL.</p>
          </div>
        </header>

        <div className="grid gap-4 sm:grid-cols-3">
          <Field
            id="pref-video"
            label="Preferred video format"
            value={draft.preferred_video_format ?? settings.preferred_video_format}
            options={VIDEO_OPTIONS}
            disabled={saving}
            onChange={(value) => setDraft((current) => ({ ...current, preferred_video_format: value }))}
          />
          <Field
            id="pref-audio"
            label="Preferred audio format"
            value={draft.preferred_audio_format ?? settings.preferred_audio_format}
            options={AUDIO_OPTIONS}
            disabled={saving}
            onChange={(value) => setDraft((current) => ({ ...current, preferred_audio_format: value }))}
          />
          <Field
            id="pref-quality"
            label="Default quality"
            value={draft.default_quality ?? settings.default_quality}
            options={QUALITY_OPTIONS}
            disabled={saving}
            onChange={(value) => setDraft((current) => ({ ...current, default_quality: value }))}
          />
        </div>

        <div className="mt-5 flex items-center gap-3">
          <button type="button" onClick={handleSave} disabled={saving || !dirty} className="btn-primary py-2.5!">
            {saved && !dirty ? <Check className="size-4" aria-hidden /> : <Save className="size-4" aria-hidden />}
            {saving ? 'Saving…' : saved && !dirty ? 'Saved' : 'Save preferences'}
          </button>
          <span className="text-xs text-slate-500" aria-live="polite">
            {dirty ? 'Unsaved changes' : 'Preferences are stored on the server for this session.'}
          </span>
        </div>
      </section>

      <section className="glass-panel p-5" aria-labelledby="storage-heading">
        <header className="mb-4 flex items-center gap-3">
          <span className="flex size-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
            <HardDrive className="size-4 text-brand-300" aria-hidden />
          </span>
          <div>
            <h2 id="storage-heading" className="text-sm font-semibold text-white">
              Server storage
            </h2>
            <p className="text-xs text-slate-400">
              These locations live on the machine running the API, not in your browser.
            </p>
          </div>
        </header>

        <dl className="space-y-0">
          <Row label="Download directory" value={settings.download_dir} mono />
          <Row
            label="Temporary file retention"
            value={`${Math.round(settings.temp_file_ttl / 60)} minutes`}
          />
          <Row
            label="Cleanup sweep interval"
            value={`${settings.cleanup_interval_seconds} seconds`}
          />
          <Row
            label="Maximum file size"
            value={settings.max_file_size === 0 ? 'No application limit' : formatBytes(settings.max_file_size)}
          />
        </dl>

        <p className="mt-4 flex items-start gap-2 rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2.5 text-[11px] leading-relaxed text-slate-400">
          <Info className="mt-0.5 size-3.5 shrink-0 text-slate-500" aria-hidden />
          In a browser deployment the server downloads the media into its own directory and then
          streams it back to you. Files are deleted automatically after the retention window, so
          MediaFetch does not keep a permanent library.
        </p>
      </section>

      <section className="glass-panel p-5" aria-labelledby="limits-heading">
        <header className="mb-4 flex items-center gap-3">
          <span className="flex size-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
            <FolderCog className="size-4 text-brand-300" aria-hidden />
          </span>
          <div>
            <h2 id="limits-heading" className="text-sm font-semibold text-white">
              Server limits
            </h2>
            <p className="text-xs text-slate-400">
              Configured by the administrator through environment variables.
            </p>
          </div>
        </header>

        <dl className="space-y-0">
          <Row label="Concurrent downloads" value={String(settings.max_concurrent_downloads)} />
          <Row
            label="API rate limit"
            value={
              settings.rate_limit_per_minute === 0
                ? 'Disabled'
                : `${settings.rate_limit_per_minute} requests / minute`
            }
          />
          <Row label="Maximum URL length" value={`${settings.max_url_length} characters`} />
          <Row
            label="Allowed browser origins"
            value={settings.cors_origins.length > 0 ? settings.cors_origins.join(', ') : 'Same origin only'}
          />
        </dl>
      </section>

      <section className="glass-panel p-5" aria-labelledby="caps-heading">
        <header className="mb-4 flex items-center gap-3">
          <span className="flex size-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
            <Server className="size-4 text-brand-300" aria-hidden />
          </span>
          <div>
            <h2 id="caps-heading" className="text-sm font-semibold text-white">
              Server capabilities
            </h2>
            <p className="text-xs text-slate-400">What this deployment can actually do.</p>
          </div>
        </header>

        <ul className="space-y-2.5">
          <li className="flex items-center gap-3 text-sm">
            <ShieldCheck className={`size-4 ${settings.yt_dlp_available ? 'text-mint-400' : 'text-rose-300'}`} aria-hidden />
            <span className="text-slate-300">yt-dlp extraction</span>
            <span className={settings.yt_dlp_available ? 'badge-success' : 'badge-danger'}>
              {settings.yt_dlp_available ? 'available' : 'missing'}
            </span>
          </li>
          <li className="flex items-center gap-3 text-sm">
            <ShieldCheck className={`size-4 ${settings.ffmpeg_available ? 'text-mint-400' : 'text-rose-300'}`} aria-hidden />
            <span className="text-slate-300">FFmpeg merge / conversion</span>
            <span className={settings.ffmpeg_available ? 'badge-success' : 'badge-danger'}>
              {settings.ffmpeg_available ? 'available' : 'missing'}
            </span>
          </li>
        </ul>

        {!settings.ffmpeg_available ? (
          <p className="mt-4 rounded-lg border border-amber-400/25 bg-amber-500/8 px-3 py-2.5 text-[11px] leading-relaxed whitespace-pre-line text-amber-200/90">
            FFmpeg is not installed on the server, so separate video and audio streams cannot be
            merged and audio cannot be converted. Install it and restart the backend:
            {'\n'}winget install --id Gyan.FFmpeg -e   (Windows)
            {'\n'}brew install ffmpeg                   (macOS)
            {'\n'}sudo apt install ffmpeg               (Debian/Ubuntu)
          </p>
        ) : null}
      </section>
    </div>
  );
}

export default SettingsPanel;

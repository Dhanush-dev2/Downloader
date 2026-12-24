import { Terminal } from 'lucide-react';

import SettingsPanel from '../components/SettingsPanel';
import { useSettings } from '../hooks/useSettings';

const ENVIRONMENT_VARIABLES = [
  ['DOWNLOAD_DIR', 'Absolute or project-relative folder for temporary media'],
  ['TEMP_FILE_TTL', 'Seconds a finished file stays on disk (default 3600)'],
  ['CLEANUP_INTERVAL_SECONDS', 'How often expired files are swept (default 300)'],
  ['MAX_CONCURRENT_DOWNLOADS', 'Jobs running at once; the rest queue (default 2)'],
  ['RATE_LIMIT_PER_MINUTE', 'Per-IP budget for /analyze and /download (default 10)'],
  ['MAX_FILE_SIZE', 'Byte cap for a single download; 0 disables it'],
  ['CORS_ORIGINS', 'Comma separated browser origins allowed to call the API'],
  ['FFMPEG_LOCATION', 'Optional folder containing the ffmpeg binary'],
] as const;

export function SettingsPage() {
  const { settings, loading, saving, error, reload, update } = useSettings();

  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-bold tracking-tight">Settings</h1>
        <p className="text-sm text-slate-400">
          Preferences for this server, and the limits it enforces on every download.
        </p>
      </header>

      <SettingsPanel
        settings={settings}
        loading={loading}
        saving={saving}
        error={error}
        onUpdate={update}
        onReload={() => {
          void reload();
        }}
      />

      <section className="glass-panel p-5" aria-labelledby="env-heading">
        <header className="mb-4 flex items-center gap-3">
          <span className="flex size-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.04]">
            <Terminal className="size-4 text-brand-300" aria-hidden />
          </span>
          <div>
            <h2 id="env-heading" className="text-sm font-semibold text-white">
              Deployment settings
            </h2>
            <p className="text-xs text-slate-400">
              These are read from the environment and can only be changed by the administrator.
            </p>
          </div>
        </header>

        <div className="overflow-hidden rounded-xl border border-white/8">
          <table className="w-full border-collapse text-left text-sm">
            <caption className="sr-only">Environment variables understood by the backend</caption>
            <thead className="bg-white/[0.04]">
              <tr>
                <th scope="col" className="px-4 py-2.5 text-xs font-semibold tracking-wide text-slate-300 uppercase">
                  Variable
                </th>
                <th scope="col" className="px-4 py-2.5 text-xs font-semibold tracking-wide text-slate-300 uppercase">
                  Purpose
                </th>
              </tr>
            </thead>
            <tbody>
              {ENVIRONMENT_VARIABLES.map(([name, purpose]) => (
                <tr key={name} className="border-t border-white/6">
                  <th scope="row" className="px-4 py-2.5 align-top font-mono text-xs font-medium text-brand-300">
                    {name}
                  </th>
                  <td className="px-4 py-2.5 align-top text-xs leading-relaxed text-slate-400">
                    {purpose}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="mt-4 text-xs leading-relaxed text-slate-500">
          Copy <code className="rounded bg-black/30 px-1.5 py-0.5 font-mono">.env.example</code> to{' '}
          <code className="rounded bg-black/30 px-1.5 py-0.5 font-mono">.env</code>, edit the values
          and restart the backend for changes to take effect.
        </p>
      </section>
    </div>
  );
}

export default SettingsPage;

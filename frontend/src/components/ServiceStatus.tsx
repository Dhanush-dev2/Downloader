import { AlertTriangle, RefreshCw, ServerCrash } from 'lucide-react';

import type { HealthResponse } from '../types';

interface ServiceStatusProps {
  health: HealthResponse | null;
  error: string | null;
  onRetry: () => void;
}

/**
 * Surfaces degraded backend capabilities (for example a missing FFmpeg) so no
 * feature silently pretends to work.
 */
export function ServiceStatus({ health, error, onRetry }: ServiceStatusProps) {
  if (error) {
    return (
      <div role="alert" className="glass-panel flex items-start gap-3 border-rose-400/30 bg-rose-500/8 p-4">
        <ServerCrash className="mt-0.5 size-5 shrink-0 text-rose-300" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-rose-100">The MediaFetch API is unreachable</p>
          <p className="mt-1 text-sm text-rose-100/85">
            Start the backend with{' '}
            <code className="rounded bg-black/30 px-1.5 py-0.5 font-mono text-xs">
              uvicorn app.main:app --reload --port 8000
            </code>{' '}
            and try again.
          </p>
          <p className="mt-2 font-mono text-[11px] text-rose-200/60">{error}</p>
          <button type="button" onClick={onRetry} className="btn-secondary mt-3 px-3! py-1.5! text-xs!">
            <RefreshCw className="size-3.5" aria-hidden />
            Retry connection
          </button>
        </div>
      </div>
    );
  }

  if (!health || health.warnings.length === 0) return null;

  return (
    <div role="status" className="glass-panel flex items-start gap-3 border-amber-400/25 bg-amber-500/8 p-4">
      <AlertTriangle className="mt-0.5 size-5 shrink-0 text-amber-300" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-amber-100">Reduced functionality</p>
        <ul className="mt-1.5 space-y-1.5 text-xs leading-relaxed whitespace-pre-line text-amber-100/85">
          {health.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export default ServiceStatus;

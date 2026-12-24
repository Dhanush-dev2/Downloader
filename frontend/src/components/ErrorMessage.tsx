import { AlertTriangle, RotateCcw } from 'lucide-react';

import { ERROR_TITLES } from '../types';

interface ErrorMessageProps {
  /** Documented error code, e.g. `UNSUPPORTED_SOURCE`. */
  code?: string | null;
  title?: string;
  message: string;
  /** Extra guidance rendered under the message. */
  hint?: string | null;
  onRetry?: () => void;
  retryLabel?: string;
}

export function ErrorMessage({
  code,
  title,
  message,
  hint,
  onRetry,
  retryLabel = 'Try again',
}: ErrorMessageProps) {
  const heading = title ?? (code ? (ERROR_TITLES[code] ?? 'Something went wrong') : 'Something went wrong');

  return (
    <div
      role="alert"
      className="animate-fade-up flex items-start gap-3 rounded-xl border border-rose-400/30 bg-rose-500/8 p-4"
    >
      <AlertTriangle className="mt-0.5 size-5 shrink-0 text-rose-300" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-rose-100">{heading}</p>
        <p className="mt-1 text-sm leading-relaxed break-words text-rose-100/85">{message}</p>
        {hint ? <p className="mt-2 text-xs leading-relaxed text-rose-100/65">{hint}</p> : null}
        {code ? (
          <p className="mt-2 font-mono text-[11px] tracking-wide text-rose-200/55">{code}</p>
        ) : null}
        {onRetry ? (
          <button type="button" onClick={onRetry} className="btn-secondary mt-3 px-3! py-1.5! text-xs!">
            <RotateCcw className="size-3.5" aria-hidden />
            {retryLabel}
          </button>
        ) : null}
      </div>
    </div>
  );
}

export default ErrorMessage;

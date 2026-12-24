import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

import { useToast, type ToastVariant } from '../hooks/useToast';

const VARIANTS: Record<
  ToastVariant,
  { icon: LucideIcon; className: string; iconClass: string }
> = {
  success: {
    icon: CheckCircle2,
    className: 'border-mint-400/35 bg-mint-500/10',
    iconClass: 'text-mint-400',
  },
  error: {
    icon: XCircle,
    className: 'border-rose-400/35 bg-rose-500/10',
    iconClass: 'text-rose-300',
  },
  warning: {
    icon: AlertTriangle,
    className: 'border-amber-400/35 bg-amber-500/10',
    iconClass: 'text-amber-300',
  },
  info: {
    icon: Info,
    className: 'border-brand-400/35 bg-brand-500/10',
    iconClass: 'text-brand-300',
  },
};

/** Bottom-right stack of transient notifications. */
export function ToastRegion() {
  const { toasts, dismiss } = useToast();

  if (toasts.length === 0) return null;

  return (
    <div
      className="pointer-events-none fixed inset-x-4 bottom-4 z-50 flex flex-col items-center gap-3 sm:inset-x-auto sm:right-6 sm:bottom-6 sm:items-end"
      aria-live="polite"
      aria-relevant="additions"
    >
      {toasts.map((toast) => {
        const variant = VARIANTS[toast.variant];
        const Icon = variant.icon;
        return (
          <div
            key={toast.id}
            role={toast.variant === 'error' ? 'alert' : 'status'}
            className={`glass-panel pointer-events-auto flex w-full max-w-sm animate-slide-in-right items-start gap-3 p-4 ${variant.className}`}
          >
            <Icon className={`mt-0.5 size-5 shrink-0 ${variant.iconClass}`} aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-white">{toast.title}</p>
              {toast.description ? (
                <p className="mt-1 text-xs leading-relaxed break-words text-slate-300">
                  {toast.description}
                </p>
              ) : null}
            </div>
            <button
              type="button"
              onClick={() => dismiss(toast.id)}
              className="rounded-lg p-1 text-slate-400 transition-colors hover:bg-white/10 hover:text-white"
              aria-label={`Dismiss notification: ${toast.title}`}
            >
              <X className="size-4" aria-hidden />
            </button>
          </div>
        );
      })}
    </div>
  );
}

export default ToastRegion;

import { Loader2 } from 'lucide-react';

interface LoadingStateProps {
  label?: string;
  /** Render skeleton placeholder bodies instead of a spinner. */
  variant?: 'spinner' | 'skeleton';
  rows?: number;
}

export function LoadingState({ label = 'Loading…', variant = 'spinner', rows = 3 }: LoadingStateProps) {
  if (variant === 'skeleton') {
    return (
      <div className="space-y-3" role="status" aria-label={label}>
        <span className="sr-only">{label}</span>
        {Array.from({ length: rows }).map((_, index) => (
          <div key={index} className="skeleton h-16 w-full" />
        ))}
      </div>
    );
  }

  return (
    <div
      className="flex items-center justify-center gap-3 py-10 text-sm text-slate-400"
      role="status"
    >
      <Loader2 className="size-5 animate-spin text-brand-400" aria-hidden />
      <span>{label}</span>
    </div>
  );
}

export default LoadingState;

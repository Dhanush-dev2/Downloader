import { ArrowDownToLine, Loader2 } from 'lucide-react';

interface DownloadButtonProps {
  onClick: () => void;
  disabled?: boolean;
  loading?: boolean;
  /** Short description of what will be downloaded, e.g. "1080p MP4". */
  summary?: string | null;
  label?: string;
}

export function DownloadButton({
  onClick,
  disabled = false,
  loading = false,
  summary,
  label = 'Download',
}: DownloadButtonProps) {
  return (
    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
      <button
        type="button"
        onClick={onClick}
        disabled={disabled || loading}
        aria-busy={loading}
        className="btn-primary h-13 min-h-13 w-full px-7 text-base sm:w-auto sm:min-w-52"
      >
        {loading ? (
          <>
            <Loader2 className="size-5 animate-spin" aria-hidden />
            Starting…
          </>
        ) : (
          <>
            <ArrowDownToLine className="size-5" aria-hidden />
            {label}
          </>
        )}
      </button>

      <p aria-live="polite" className="text-sm text-slate-400">
        {summary ? (
          <>
            Selected: <span className="font-semibold text-slate-200">{summary}</span>
          </>
        ) : (
          'Choose a format above to enable the download.'
        )}
      </p>
    </div>
  );
}

export default DownloadButton;

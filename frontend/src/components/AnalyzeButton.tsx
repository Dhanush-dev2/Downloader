import { Loader2, Search } from 'lucide-react';

interface AnalyzeButtonProps {
  onClick: () => void;
  loading?: boolean;
  disabled?: boolean;
}

export function AnalyzeButton({ onClick, loading = false, disabled = false }: AnalyzeButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled || loading}
      aria-busy={loading}
      className="btn-primary h-14 w-full px-6 text-base sm:w-auto sm:min-w-40"
    >
      {loading ? (
        <>
          <Loader2 className="size-5 animate-spin" aria-hidden />
          Analyzing…
        </>
      ) : (
        <>
          <Search className="size-5" aria-hidden />
          Analyze
        </>
      )}
    </button>
  );
}

export default AnalyzeButton;

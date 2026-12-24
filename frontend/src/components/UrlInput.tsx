import { ClipboardPaste, Link2, X } from 'lucide-react';
import { useCallback, type KeyboardEvent, type RefObject } from 'react';

import { useToast } from '../hooks/useToast';

interface UrlInputProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  disabled?: boolean;
  inputRef?: RefObject<HTMLInputElement | null>;
  describedBy?: string;
}

export function UrlInput({
  value,
  onChange,
  onSubmit,
  disabled = false,
  inputRef,
  describedBy,
}: UrlInputProps) {
  const { push } = useToast();

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter' && !disabled) {
      event.preventDefault();
      onSubmit();
    }
  };

  const handlePaste = useCallback(async () => {
    if (disabled) return;
    if (!navigator.clipboard?.readText) {
      push({
        variant: 'info',
        title: 'Paste with the keyboard',
        description: 'This browser does not expose the clipboard API. Use Ctrl+V in the field.',
      });
      inputRef?.current?.focus();
      return;
    }
    try {
      const text = (await navigator.clipboard.readText()).trim();
      if (!text) {
        push({ variant: 'warning', title: 'Clipboard is empty' });
        return;
      }
      onChange(text);
      inputRef?.current?.focus();
    } catch {
      push({
        variant: 'warning',
        title: 'Clipboard permission denied',
        description: 'Paste manually with Ctrl+V (⌘V on macOS).',
      });
      inputRef?.current?.focus();
    }
  }, [disabled, inputRef, onChange, push]);

  return (
    <div className="relative">
      <Link2
        className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-slate-500"
        aria-hidden
      />
      <input
        ref={inputRef}
        type="url"
        inputMode="url"
        autoComplete="off"
        spellCheck={false}
        enterKeyHint="go"
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="Paste video or audio URL"
        aria-label="Media URL"
        aria-describedby={describedBy}
        className="input-field h-14 pr-28! pl-12! text-base sm:text-[15px]"
      />

      <div className="absolute top-1/2 right-2.5 flex -translate-y-1/2 items-center gap-1">
        {value ? (
          <button
            type="button"
            onClick={() => {
              onChange('');
              inputRef?.current?.focus();
            }}
            disabled={disabled}
            className="rounded-lg p-2 text-slate-400 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-40"
            aria-label="Clear the URL field"
          >
            <X className="size-4" aria-hidden />
          </button>
        ) : null}

        <button
          type="button"
          onClick={() => {
            void handlePaste();
          }}
          disabled={disabled}
          className="rounded-lg p-2 text-slate-400 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-40"
          aria-label="Paste from clipboard"
          title="Paste from clipboard"
        >
          <ClipboardPaste className="size-4" aria-hidden />
        </button>
      </div>
    </div>
  );
}

export default UrlInput;

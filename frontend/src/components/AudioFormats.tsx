import { AlertTriangle, Check, Info, Music } from 'lucide-react';

import type { MediaFormat, OutputOptions } from '../types';
import { approximateSize, describeFormat, formatCodec } from '../utils/format';
import { OptionChips } from './VideoFormats';

const LOSSLESS = new Set(['flac', 'wav', 'aac']);

interface AudioFormatsProps {
  formats: MediaFormat[];
  selectedId: string | null;
  onSelect: (format: MediaFormat) => void;
  options: OutputOptions;
  container: string;
  onContainerChange: (value: string) => void;
  bitrate: number;
  onBitrateChange: (value: number) => void;
  disabled?: boolean;
}

export function AudioFormats({
  formats,
  selectedId,
  onSelect,
  options,
  container,
  onContainerChange,
  bitrate,
  onBitrateChange,
  disabled = false,
}: AudioFormatsProps) {
  const showBitrates =
    options.ffmpeg_available &&
    options.audio_bitrates.length > 0 &&
    container !== 'original' &&
    !LOSSLESS.has(container);

  return (
    <div className="space-y-4">
      {formats.length === 0 ? (
        <p className="rounded-xl border border-dashed border-white/12 px-4 py-6 text-center text-sm text-slate-400">
          This source does not expose a separate audio stream.
        </p>
      ) : (
        <fieldset disabled={disabled}>
          <legend className="sr-only">Choose an audio track</legend>
          <div className="grid gap-2.5 sm:grid-cols-2" role="radiogroup" aria-label="Audio track">
            {formats.map((format) => {
              const checked = format.format_id === selectedId;
              const details = describeFormat([
                format.container ? format.container.toUpperCase() : null,
                formatCodec(format.acodec),
                format.abr ? `${Math.round(format.abr)} kbps` : null,
                format.filesize ? approximateSize(format.filesize) : null,
              ]);

              return (
                <label
                  key={format.format_id}
                  className={[
                    'glass-card relative flex cursor-pointer flex-col gap-1.5 p-3.5 transition-all duration-200',
                    checked
                      ? 'border-brand-400/70 bg-brand-500/10 shadow-[0_0_0_1px_rgba(124,108,255,0.35)]'
                      : 'hover:border-white/20 hover:bg-white/[0.06]',
                    disabled ? 'cursor-not-allowed opacity-55' : '',
                  ].join(' ')}
                >
                  <input
                    type="radio"
                    name="audio-format"
                    value={format.format_id}
                    checked={checked}
                    disabled={disabled}
                    onChange={() => onSelect(format)}
                    className="sr-only"
                  />
                  <div className="flex items-start justify-between gap-3">
                    <span className="inline-flex items-center gap-2 text-sm font-semibold text-white">
                      <Music className="size-3.5 text-brand-300" aria-hidden />
                      {format.label}
                    </span>
                    {checked ? (
                      <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-brand-500">
                        <Check className="size-3 text-white" aria-hidden />
                      </span>
                    ) : null}
                  </div>
                  <p className="text-xs text-slate-400">{details || 'Audio stream'}</p>
                  {format.recommended ? (
                    <span className="badge-success w-fit normal-case">Best available</span>
                  ) : null}
                </label>
              );
            })}
          </div>
        </fieldset>
      )}

      <OptionChips
        name="audio-container"
        legend="Convert to"
        options={options.audio_containers}
        value={container}
        onChange={onContainerChange}
        disabled={disabled}
        hint={
          options.ffmpeg_available
            ? 'Keeping the original avoids re-encoding. MP3 and M4A are the most portable.'
            : 'FFmpeg is not installed, so audio can only be saved in its original format.'
        }
      />

      {showBitrates ? (
        <fieldset disabled={disabled}>
          <legend className="mb-2 text-xs font-semibold tracking-wide text-slate-400 uppercase">
            Bitrate
          </legend>
          <div className="flex flex-wrap gap-2">
            {options.audio_bitrates.map((value) => {
              const checked = value === bitrate;
              return (
                <label
                  key={value}
                  className={[
                    'cursor-pointer rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors select-none',
                    checked
                      ? 'border-brand-400/70 bg-brand-500/18 text-brand-200'
                      : 'border-white/12 bg-white/[0.04] text-slate-300 hover:border-white/25 hover:text-white',
                  ].join(' ')}
                >
                  <input
                    type="radio"
                    name="audio-bitrate"
                    value={value}
                    checked={checked}
                    disabled={disabled}
                    onChange={() => onBitrateChange(value)}
                    className="sr-only"
                  />
                  {value} kbps
                </label>
              );
            })}
          </div>
        </fieldset>
      ) : null}

      {options.audio_containers.length > 1 ? (
        <p className="flex items-start gap-2 rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2.5 text-[11px] leading-relaxed text-slate-400">
          <Info className="mt-0.5 size-3.5 shrink-0 text-slate-500" aria-hidden />
          Converting cannot improve the source quality. Choosing a higher bitrate than the original
          only avoids a second round of loss.
        </p>
      ) : null}

      {!options.ffmpeg_available ? (
        <p className="flex items-start gap-2 rounded-lg border border-amber-400/25 bg-amber-500/8 px-3 py-2.5 text-[11px] leading-relaxed text-amber-200/90">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {options.ffmpeg_hint ??
            'FFmpeg is required to convert audio. Install FFmpeg on the server to enable MP3, M4A and Opus output.'}
        </p>
      ) : null}
    </div>
  );
}

export default AudioFormats;

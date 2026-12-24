import { AlertTriangle, Check, Layers } from 'lucide-react';

import type { MediaFormat } from '../types';
import {
  approximateSize,
  describeFormat,
  formatCodec,
  formatFps,
  formatResolution,
} from '../utils/format';

interface VideoFormatsProps {
  formats: MediaFormat[];
  selectedId: string | null;
  onSelect: (format: MediaFormat) => void;
  containers: string[];
  container: string;
  onContainerChange: (value: string) => void;
  ffmpegAvailable: boolean;
  disabled?: boolean;
}

export const CONTAINER_LABELS: Record<string, string> = {
  original: 'Keep original',
  mp4: 'MP4',
  mkv: 'MKV',
  webm: 'WebM',
  mov: 'MOV',
  mp3: 'MP3',
  m4a: 'M4A',
  opus: 'Opus',
  aac: 'AAC',
  ogg: 'Ogg',
  flac: 'FLAC',
  wav: 'WAV',
};

export function containerLabel(value: string): string {
  return CONTAINER_LABELS[value] ?? value.toUpperCase();
}

/** Chips used for both the video container and the audio output format. */
export function OptionChips({
  name,
  options,
  value,
  onChange,
  disabled,
  legend,
  hint,
}: {
  name: string;
  options: string[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  legend: string;
  hint?: string | null;
}) {
  return (
    <fieldset disabled={disabled} className="min-w-0">
      <legend className="mb-2 text-xs font-semibold tracking-wide text-slate-400 uppercase">
        {legend}
      </legend>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => {
          const checked = option === value;
          return (
            <label
              key={option}
              className={[
                'cursor-pointer rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors select-none',
                checked
                  ? 'border-brand-400/70 bg-brand-500/18 text-brand-200'
                  : 'border-white/12 bg-white/[0.04] text-slate-300 hover:border-white/25 hover:text-white',
                disabled ? 'cursor-not-allowed opacity-50' : '',
              ].join(' ')}
            >
              <input
                type="radio"
                name={name}
                value={option}
                checked={checked}
                disabled={disabled}
                onChange={() => onChange(option)}
                className="sr-only"
              />
              {containerLabel(option)}
            </label>
          );
        })}
      </div>
      {hint ? <p className="mt-2 text-[11px] leading-relaxed text-slate-500">{hint}</p> : null}
    </fieldset>
  );
}

export function VideoFormats({
  formats,
  selectedId,
  onSelect,
  containers,
  container,
  onContainerChange,
  ffmpegAvailable,
  disabled = false,
}: VideoFormatsProps) {
  if (formats.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-white/12 px-4 py-6 text-center text-sm text-slate-400">
        This source does not offer any video-only renditions. Try the Audio tab.
      </p>
    );
  }

  return (
    <div className="space-y-4">
      <fieldset disabled={disabled}>
        <legend className="sr-only">Choose a video quality</legend>
        <div className="grid gap-2.5 sm:grid-cols-2" role="radiogroup" aria-label="Video quality">
          {formats.map((format) => {
            const checked = format.format_id === selectedId;
            const blocked = format.requires_merge && !ffmpegAvailable;
            const details = describeFormat([
              format.container ? format.container.toUpperCase() : null,
              formatCodec(format.vcodec),
              formatFps(format.fps),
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
                  disabled || blocked ? 'cursor-not-allowed opacity-55' : '',
                ].join(' ')}
              >
                <input
                  type="radio"
                  name="video-format"
                  value={format.format_id}
                  checked={checked}
                  disabled={disabled || blocked}
                  onChange={() => onSelect(format)}
                  className="sr-only"
                />
                <div className="flex items-start justify-between gap-3">
                  <span className="text-sm font-semibold text-white">{format.label}</span>
                  {checked ? (
                    <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-brand-500">
                      <Check className="size-3 text-white" aria-hidden />
                    </span>
                  ) : null}
                </div>

                <p className="text-xs text-slate-400">{details || 'Video stream'}</p>

                <div className="flex flex-wrap items-center gap-1.5">
                  {format.resolution ? (
                    <span className="badge normal-case">{formatResolution(format.resolution, format.height)}</span>
                  ) : null}
                  {format.requires_merge ? (
                    <span className="badge border-amber-400/30 bg-amber-500/10 text-amber-200 normal-case">
                      <Layers className="size-3" aria-hidden />
                      Needs merging
                    </span>
                  ) : null}
                  {format.recommended ? (
                    <span className="badge-success normal-case">Best available</span>
                  ) : null}
                </div>

                {blocked ? (
                  <p className="mt-0.5 flex items-start gap-1.5 text-[11px] leading-relaxed text-amber-200/90">
                    <AlertTriangle className="mt-0.5 size-3 shrink-0" aria-hidden />
                    FFmpeg is required to combine this video with its audio track.
                  </p>
                ) : null}
              </label>
            );
          })}
        </div>
      </fieldset>

      <OptionChips
        name="video-container"
        legend="Output container"
        options={containers}
        value={container}
        onChange={onContainerChange}
        disabled={disabled}
        hint={
          ffmpegAvailable
            ? 'MP4 is the safest choice for phones and browsers. Remuxing copies the streams, so quality is preserved.'
            : 'FFmpeg is not installed, so the original container is kept.'
        }
      />
    </div>
  );
}

export default VideoFormats;

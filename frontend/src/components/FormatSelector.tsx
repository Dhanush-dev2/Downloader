import { Film, Music } from 'lucide-react';
import { useMemo } from 'react';

import type { MediaFormat, OutputOptions } from '../types';
import AudioFormats from './AudioFormats';
import VideoFormats from './VideoFormats';

export type FormatTab = 'video' | 'audio';

interface FormatSelectorProps {
  formats: MediaFormat[];
  options: OutputOptions;
  tab: FormatTab;
  onTabChange: (tab: FormatTab) => void;
  selectedVideoId: string | null;
  selectedAudioId: string | null;
  onSelectVideo: (format: MediaFormat) => void;
  onSelectAudio: (format: MediaFormat) => void;
  videoContainer: string;
  onVideoContainerChange: (value: string) => void;
  audioContainer: string;
  onAudioContainerChange: (value: string) => void;
  audioBitrate: number;
  onAudioBitrateChange: (value: number) => void;
  disabled?: boolean;
}

export function FormatSelector({
  formats,
  options,
  tab,
  onTabChange,
  selectedVideoId,
  selectedAudioId,
  onSelectVideo,
  onSelectAudio,
  videoContainer,
  onVideoContainerChange,
  audioContainer,
  onAudioContainerChange,
  audioBitrate,
  onAudioBitrateChange,
  disabled = false,
}: FormatSelectorProps) {
  const videoFormats = useMemo(() => formats.filter((format) => format.kind === 'video'), [formats]);
  const audioFormats = useMemo(() => formats.filter((format) => format.kind === 'audio'), [formats]);

  const tabs: Array<{ id: FormatTab; label: string; icon: typeof Film; count: number }> = [
    { id: 'video', label: 'Video', icon: Film, count: videoFormats.length },
    { id: 'audio', label: 'Audio', icon: Music, count: audioFormats.length },
  ];

  return (
    <section className="glass-panel animate-fade-up p-5" aria-labelledby="format-heading">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 id="format-heading" className="text-sm font-semibold tracking-wide text-white uppercase">
          Choose a format
        </h2>

        <div
          role="tablist"
          aria-label="Media type"
          className="inline-flex rounded-xl border border-white/10 bg-white/[0.04] p-1"
        >
          {tabs.map(({ id, label, icon: Icon, count }) => {
            const selected = id === tab;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                id={`tab-${id}`}
                aria-selected={selected}
                aria-controls={`panel-${id}`}
                tabIndex={selected ? 0 : -1}
                disabled={disabled}
                onClick={() => onTabChange(id)}
                className={[
                  'inline-flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-medium transition-colors',
                  selected ? 'bg-brand-500 text-white' : 'text-slate-300 hover:text-white',
                  disabled ? 'cursor-not-allowed opacity-60' : '',
                ].join(' ')}
              >
                <Icon className="size-4" aria-hidden />
                {label}
                <span className="text-xs opacity-70">{count}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div
        role="tabpanel"
        id={`panel-${tab}`}
        aria-labelledby={`tab-${tab}`}
        className="animate-fade-in"
      >
        {tab === 'video' ? (
          <VideoFormats
            formats={videoFormats}
            selectedId={selectedVideoId}
            onSelect={onSelectVideo}
            containers={options.video_containers}
            container={videoContainer}
            onContainerChange={onVideoContainerChange}
            ffmpegAvailable={options.ffmpeg_available}
            disabled={disabled}
          />
        ) : (
          <AudioFormats
            formats={audioFormats}
            selectedId={selectedAudioId}
            onSelect={onSelectAudio}
            options={options}
            container={audioContainer}
            onContainerChange={onAudioContainerChange}
            bitrate={audioBitrate}
            onBitrateChange={onAudioBitrateChange}
            disabled={disabled}
          />
        )}
      </div>
    </section>
  );
}

export default FormatSelector;

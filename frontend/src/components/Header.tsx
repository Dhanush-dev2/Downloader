import { Activity, Download, Home, Settings, ShieldCheck } from 'lucide-react';
import { NavLink } from 'react-router-dom';

import type { HealthResponse } from '../types';

interface HeaderProps {
  health: HealthResponse | null;
  healthError: string | null;
  activeCount: number;
}

const NAV_ITEMS = [
  { to: '/', label: 'Home', icon: Home },
  { to: '/downloads', label: 'Downloads', icon: Download },
  { to: '/settings', label: 'Settings', icon: Settings },
] as const;

export function Header({ health, healthError, activeCount }: HeaderProps) {
  const apiOnline = Boolean(health?.api) && !healthError;

  return (
    <header className="sticky top-0 z-40 border-b border-white/8 bg-ink-950/75 backdrop-blur-xl">
      <div className="mx-auto flex max-w-6xl flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <NavLink
          to="/"
          className="flex items-center gap-3 rounded-xl focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brand-400"
          aria-label="MediaFetch home"
        >
          <span className="flex size-9 items-center justify-center rounded-xl bg-gradient-to-br from-brand-400 to-brand-600 shadow-[0_8px_22px_-10px_rgba(124,108,255,0.95)]">
            <Download className="size-5 text-white" aria-hidden />
          </span>
          <span className="flex flex-col leading-none">
            <span className="text-base font-bold tracking-tight text-white">MediaFetch</span>
            <span className="mt-0.5 text-[11px] text-slate-400">
              Download video and audio from supported public sources
            </span>
          </span>
        </NavLink>

        <nav aria-label="Primary" className="flex items-center gap-1">
          {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/'}
              className={({ isActive }) =>
                [
                  'relative inline-flex items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors',
                  isActive
                    ? 'bg-white/10 text-white'
                    : 'text-slate-300 hover:bg-white/6 hover:text-white',
                ].join(' ')
              }
            >
              <Icon className="size-4" aria-hidden />
              {label}
              {label === 'Downloads' && activeCount > 0 ? (
                <span
                  className="ml-0.5 inline-flex min-w-5 items-center justify-center rounded-full bg-brand-500 px-1.5 py-0.5 text-[11px] font-bold text-white"
                  aria-label={`${activeCount} active download${activeCount === 1 ? '' : 's'}`}
                >
                  {activeCount}
                </span>
              ) : null}
            </NavLink>
          ))}
        </nav>
      </div>

      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-1 px-4 pb-2.5 text-[11px] text-slate-400 sm:px-6">
        <span className="inline-flex items-center gap-1.5">
          <span
            className={`size-1.5 rounded-full ${apiOnline ? 'animate-pulse-soft bg-mint-400' : 'bg-rose-400'}`}
            aria-hidden
          />
          API {apiOnline ? 'online' : 'offline'}
        </span>
        {health ? (
          <>
            <span className="inline-flex items-center gap-1.5">
              <Activity className="size-3" aria-hidden />
              yt-dlp {health.yt_dlp ? 'ready' : 'missing'}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck className="size-3" aria-hidden />
              FFmpeg {health.ffmpeg ? 'ready' : 'missing'}
            </span>
            {health.max_concurrent_downloads ? (
              <span className="hidden sm:inline">
                up to {health.max_concurrent_downloads} concurrent
              </span>
            ) : null}
          </>
        ) : null}
      </div>
    </header>
  );
}

export default Header;

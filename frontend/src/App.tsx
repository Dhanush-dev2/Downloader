import { useEffect } from 'react';
import { Link, Route, Routes, useLocation } from 'react-router-dom';

import Header from './components/Header';
import ToastRegion from './components/Toast';
import { useDownloads } from './context/DownloadContext';
import { useHealth } from './hooks/useHealth';
import DownloadsPage from './pages/DownloadsPage';
import HomePage from './pages/HomePage';
import NotFoundPage from './pages/NotFoundPage';
import SettingsPage from './pages/SettingsPage';

export function App() {
  const { health, error, refresh } = useHealth();
  const { activeCount } = useDownloads();
  const location = useLocation();

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }, [location.pathname]);

  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-brand-500 focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white"
      >
        Skip to content
      </a>

      <Header health={health} healthError={error} activeCount={activeCount} />

      <main id="main-content" className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8">
        <Routes>
          <Route path="/" element={<HomePage health={health} healthError={error} onHealthRetry={() => void refresh()} />} />
          <Route path="/downloads" element={<DownloadsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>

      <footer className="border-t border-white/8 px-4 py-6 sm:px-6">
        <div className="mx-auto flex max-w-6xl flex-col gap-2 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between">
          <p>
            MediaFetch downloads public media only. DRM-protected, private and paywalled content is
            not supported.
          </p>
          <p className="flex items-center gap-4">
            <a
              href="/docs"
              target="_blank"
              rel="noreferrer"
              className="transition-colors hover:text-slate-300"
            >
              API docs
            </a>
            <Link to="/settings" className="transition-colors hover:text-slate-300">
              Settings
            </Link>
          </p>
        </div>
      </footer>

      <ToastRegion />
    </div>
  );
}

export default App;

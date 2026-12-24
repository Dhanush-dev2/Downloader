import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { HashRouter } from 'react-router-dom';

import App from './App';
import { DownloadProvider } from './context/DownloadContext';
import { ToastProvider } from './context/ToastContext';
import './index.css';

const container = document.getElementById('root');
if (!container) {
  throw new Error('MediaFetch could not find the #root element.');
}

createRoot(container).render(
  <StrictMode>
    {/* Hash routing keeps deep links working when the API serves the built SPA. */}
    <HashRouter>
      <ToastProvider>
        <DownloadProvider>
          <App />
        </DownloadProvider>
      </ToastProvider>
    </HashRouter>
  </StrictMode>,
);

import { api } from '../services/api';

/**
 * Ask the browser to fetch a URL as a file.
 *
 * A hidden anchor is used instead of `window.location` so the SPA keeps its
 * state; the server's `Content-Disposition: attachment` header makes the
 * browser treat the response as a download rather than a navigation.
 */
function triggerDownload(href: string): void {
  const anchor = document.createElement('a');
  anchor.href = href;
  anchor.rel = 'noopener';
  anchor.style.display = 'none';
  document.body.appendChild(anchor);
  anchor.click();
  window.setTimeout(() => anchor.remove(), 0);
}

/** Download the finished file of a media job. */
export function triggerFileDownload(downloadId: string): void {
  triggerDownload(api.fileUrl(downloadId));
}

/** Download one finished, selected file of a torrent job. */
export function triggerTorrentFileDownload(downloadId: string, fileIndex: number): void {
  triggerDownload(api.torrentFileUrl(downloadId, fileIndex));
}

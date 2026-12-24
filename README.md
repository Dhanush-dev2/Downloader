# MediaFetch

**Download video and audio from supported public sources.**

MediaFetch analyses a public media URL, shows the formats that source really
offers, downloads the one you pick with a background job, reports genuine
transfer progress, and hands the finished file back to your browser.

It is a real downloader: the metadata comes from `yt-dlp`, the bytes come from
`yt-dlp` or a streaming HTTP client, and merging/conversion is done by FFmpeg.

> **Scope and legality**
> MediaFetch only works with **publicly accessible** media. It does **not**
> circumvent DRM, authentication, paywalls, captchas, geo-restrictions or any
> other access control, and it never touches private content. If a source
> cannot be downloaded, it says so instead of trying to work around it. You are
> responsible for respecting the terms of service and the copyright of whatever
> you download.

---

## Table of contents

1. [Features](#1-features)
2. [Architecture](#2-architecture)
3. [Project structure](#3-project-structure)
4. [Technologies used](#4-technologies-used)
5. [Prerequisites](#5-prerequisites)
6. [Installation](#6-installation)
7. [Running locally (Windows PowerShell)](#7-running-locally-windows-powershell)
8. [Running locally (macOS / Linux)](#8-running-locally-macos--linux)
9. [FFmpeg setup](#9-ffmpeg-setup)
10. [Environment variables](#10-environment-variables)
11. [API reference](#11-api-reference)
12. [Error codes](#12-error-codes)
13. [Docker](#13-docker)
14. [Testing](#14-testing)
15. [Security model](#15-security-model)
16. [Known limitations](#16-known-limitations)
17. [Adding Redis / Celery later](#17-adding-redis--celery-later)
18. [Deploying later](#18-deploying-later)
19. [Troubleshooting](#19-troubleshooting)

---

## 1. Features

**Analysis**

- Accepts any `http`/`https` URL and validates it before anything else runs.
- Detects direct media URLs (`.mp4`, `.webm`, `.mkv`, `.mov`, `.m4v`, `.mp3`,
  `.m4a`, `.wav`, `.ogg`, `.flac`, …) by inspecting real HTTP headers, then
  streams them over plain HTTP with chunked writes.
- Falls back to `yt-dlp` for everything else, so support tracks whatever the
  installed version supports - YouTube, YouTube Shorts, Vimeo, TikTok,
  Instagram, Facebook, Reddit, X/Twitter, Twitch, SoundCloud and more.
- Returns real metadata: title, thumbnail, duration, uploader, source, live
  status, warnings.
- Lists only formats the extractor actually reported, with resolution,
  container, codec, FPS and estimated size where available.

**Downloading**

- Background jobs: `POST /api/download` returns a `download_id` immediately.
- Real progress from `yt-dlp` progress hooks and the HTTP transfer loop -
  percentage, bytes, throughput and ETA. No simulated progress.
- `MAX_CONCURRENT_DOWNLOADS` limits parallelism; extra jobs stay `queued`.
- Cancellation stops the transfer, aborts FFmpeg and deletes partial files.
- Separate video/audio streams are merged with FFmpeg (stream copy first,
  re-encode only when the target container cannot hold the codecs).
- Audio extraction/conversion to MP3, M4A, Opus, AAC, Ogg, FLAC and WAV.
- Finished files are streamed back with a sanitised `Content-Disposition`.

**Operations**

- Automatic cleanup of expired files on a timer, plus a sweep of files left
  behind by a previous crash.
- Structured JSON logging with a request id and no secrets.
- Per-IP rate limiting on the expensive endpoints.
- `/api/health` reports exactly which dependencies are available.
- Interactive API docs at `/docs` and `/redoc`.

**Interface**

- Dark, glassy, responsive React UI with loading, empty and error states.
- Home / Downloads / Settings pages, live download cards, session history.
- Keyboard navigable, real radio-group semantics, ARIA labels, visible focus
  rings, reduced-motion support.

---

## 2. Architecture

```
Browser (React + TypeScript + Tailwind)
   │  fetch /api/*
   ▼
FastAPI REST API
   │
   ├── Media Analyzer ──► Direct HTTP probe ──► Direct media file?
   │                  └─► yt-dlp extraction ──► formats
   │
   ├── Download Job Manager (queue, concurrency, progress, cancel, expiry)
   │        │
   │        └── Downloader ──► yt-dlp (streams) / HTTP client (direct files)
   │                     └──► FFmpeg (merge, remux, audio conversion)
   │
   └── Temporary storage (downloads/<job-id>/)
            │
            └── StreamingResponse ──► Browser download
```

The request path never blocks: analysis runs in a worker thread bounded by a
semaphore, and downloads run in background tasks bounded by a second semaphore.

---

## 3. Project structure

```
mediafetch/
├── backend/
│   ├── app/
│   │   ├── main.py                 FastAPI app, lifespan, static frontend mount
│   │   ├── config.py               Pydantic settings (.env driven)
│   │   ├── deps.py                 Service singletons
│   │   ├── logging_config.py       Structured JSON logging + redaction
│   │   ├── middleware.py           Request ids, access logs, client IP
│   │   ├── api/
│   │   │   ├── health.py           GET  /api/health
│   │   │   ├── analyze.py          POST /api/analyze
│   │   │   ├── downloads.py        POST /api/download, status, file, cancel, history
│   │   │   └── settings.py         GET/PATCH /api/settings
│   │   ├── services/
│   │   │   ├── analyzer.py         Media Analyzer (direct probe + yt-dlp)
│   │   │   ├── ytdlp_service.py    Extraction, error mapping, stream downloads
│   │   │   ├── direct_downloader.py Streaming HTTP client with redirect SSRF checks
│   │   │   ├── ffmpeg_service.py   merge_video_audio / remux_video / convert_audio
│   │   │   ├── downloader.py       Turns a plan into one finished file
│   │   │   ├── job_manager.py      Job lifecycle, queue, progress, cancellation
│   │   │   ├── cleanup.py          TTL sweeper + crash recovery
│   │   │   ├── cache.py            Short-lived analysis cache
│   │   │   └── diagnostics.py      Startup validation and health collection
│   │   ├── models/                 Pydantic schemas + DownloadJob domain model
│   │   └── utils/
│   │       ├── security.py         SSRF-safe URL validation
│   │       ├── filenames.py        Sanitisation, safe_join, Content-Disposition
│   │       ├── errors.py           Error codes, handlers, no traceback leakage
│   │       ├── media.py            Format parsing and human formatting
│   │       └── rate_limit.py       Sliding-window limiter
│   ├── scripts/smoke_check.py      Live end-to-end check against a running API
│   ├── tests/                      216 offline unit tests
│   ├── requirements.txt
│   ├── pyproject.toml              pytest + ruff configuration
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── components/             16 reusable UI components
│   │   ├── pages/                  HomePage, DownloadsPage, SettingsPage, NotFound
│   │   ├── hooks/                  useHealth, useSettings, useToast
│   │   ├── context/                ToastProvider, DownloadProvider (polling)
│   │   ├── services/api.ts         Typed API client + ApiError
│   │   ├── types/                  Types mirroring the API contract
│   │   ├── utils/                  Formatting + file download helper
│   │   ├── App.tsx
│   │   ├── main.tsx
│   │   └── index.css               Tailwind v4 theme, glass components
│   ├── package.json
│   ├── vite.config.ts              Dev proxy /api -> :8000
│   ├── tsconfig.json
│   ├── nginx.conf.template         Production reverse proxy
│   └── Dockerfile
├── downloads/                      Temporary media (auto-cleaned, git-ignored)
├── .env.example
├── .gitignore
├── docker-compose.yml
└── README.md
```

---

## 4. Technologies used

| Layer     | Technology                                                          |
| --------- | ------------------------------------------------------------------- |
| Frontend  | React 19, TypeScript 5.9, Vite 6, Tailwind CSS 4, lucide-react      |
| Routing   | react-router-dom 7 (hash router, so deep links work from static files) |
| Backend   | Python 3.12, FastAPI, Uvicorn, Pydantic v2 + pydantic-settings      |
| Extraction| yt-dlp                                                              |
| Media     | FFmpeg / FFprobe (subprocess with argument arrays, never `shell=True`) |
| HTTP      | httpx (streaming client with manual, validated redirect handling)   |
| Testing   | pytest + pytest-asyncio, FastAPI TestClient                         |
| Packaging | Docker (python:3.12-slim + nginx:alpine), Docker Compose            |

---

## 5. Prerequisites

- **Python 3.12 or newer** (`python --version`)
- **Node.js 20 or newer** and npm (`node --version`)
- **FFmpeg and FFprobe on your `PATH`** - see [FFmpeg setup](#9-ffmpeg-setup)

FFmpeg (and its companion tool FFprobe) are **system dependencies, not Python/pip
requirements** — do not add them to `backend/requirements.txt`. FFmpeg is
required for merging separate video/audio streams, remuxing into a different
container, and converting audio. Without it MediaFetch still runs and still
downloads ready-made ("muxed") formats and direct files - it reports
`"ffmpeg": false` from `/api/health` and the UI disables the features it cannot
honour.

---

## 6. Installation

Install both halves once, then use the run commands in sections 7/8.

```bash
# Backend
cd backend
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# Frontend
cd ../frontend
npm install

# Configuration (optional - every value has a usable default)
cd ..
cp .env.example .env
```

---

## 7. Running locally (Windows PowerShell)

### Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# If script execution is blocked:
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend (second terminal)

```powershell
cd frontend
npm install
npm run dev
```

### URLs

| What             | URL                              |
| ---------------- | -------------------------------- |
| Frontend         | http://localhost:5173            |
| Backend          | http://localhost:8000            |
| Health check     | http://localhost:8000/api/health |
| Swagger UI       | http://localhost:8000/docs       |
| ReDoc            | http://localhost:8000/redoc      |

During development Vite proxies `/api` to `http://127.0.0.1:8000`, so the
browser stays on a single origin.

### Production build served by FastAPI

If `frontend/dist` exists, the backend also serves the built SPA at
`http://localhost:8000/`:

```powershell
cd frontend
npm run build

cd ..\backend
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --port 8000
```

---

## 8. Running locally (macOS / Linux)

```bash
# Terminal 1 - backend
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Terminal 2 - frontend
cd frontend
npm install
npm run dev
```

---

## 9. FFmpeg setup

FFmpeg and FFprobe are **system-level executables**, not Python packages. Do not
add `ffmpeg` to `backend/requirements.txt`. MediaFetch automatically detects
both `ffmpeg` and `ffprobe` on `PATH` (or at `FFMPEG_LOCATION` if set) and
passes the resolved location to `yt-dlp`.

### Windows

Install FFmpeg (which includes both `ffmpeg` and `ffprobe`):

```powershell
winget install --id Gyan.FFmpeg -e
```

**Restart your terminal** (close and reopen PowerShell / Command Prompt / VS Code
terminal) so the updated `PATH` is picked up, then verify both executables:

```powershell
ffmpeg -version
ffprobe -version
```

Alternatives: `choco install ffmpeg`, `scoop install ffmpeg`, or download a
build from <https://www.gyan.dev/ffmpeg/builds/> and add its `bin` folder to
`PATH`.

### Linux

Debian / Ubuntu:

```bash
sudo apt update && sudo apt install -y ffmpeg
```

Fedora:

```bash
sudo dnf install -y ffmpeg-free
```

Arch Linux:

```bash
sudo pacman -S ffmpeg
```

Verify both executables are available:

```bash
ffmpeg -version
ffprobe -version
```

### macOS

```bash
brew install ffmpeg
ffmpeg -version
ffprobe -version
```

### Using a custom path (`FFMPEG_LOCATION`)

If FFmpeg is installed outside your `PATH`, set `FFMPEG_LOCATION` in `.env` to
the folder containing `ffmpeg` and `ffprobe` (or directly to the `ffmpeg`
executable — MediaFetch checks alongside it for `ffprobe`):

```dotenv
# .env
FFMPEG_LOCATION=C:\tools\ffmpeg\bin
```

Leave `FFMPEG_LOCATION` empty to detect `ffmpeg` and `ffprobe` automatically
from `PATH`.

### Docker

Nothing to install manually — `backend/Dockerfile` installs `ffmpeg` (which
includes `ffprobe` on Debian) once in the production image and verifies both
`ffmpeg -version` and `ffprobe -version` during the Docker build.

---

## 10. Environment variables

Copy `.env.example` to `.env` and adjust. All values are optional.

| Variable                   | Default                                    | Meaning                                                              |
| -------------------------- | ------------------------------------------ | -------------------------------------------------------------------- |
| `APP_NAME`                 | `MediaFetch`                               | Displayed application name                                           |
| `APP_HOST` / `APP_PORT`    | `0.0.0.0` / `8000`                         | Used by `python -m app.main`                                         |
| `LOG_LEVEL`                | `INFO`                                     | `CRITICAL` … `DEBUG`                                                 |
| `DEBUG`                    | `false`                                    | Human-readable logs instead of JSON                                  |
| `DOWNLOAD_DIR`             | `./downloads`                              | Temporary storage (relative paths resolve from the project root)     |
| `TEMP_FILE_TTL`            | `3600`                                     | Seconds a finished file is kept                                      |
| `CLEANUP_INTERVAL_SECONDS` | `300`                                      | How often expired files are swept                                    |
| `MAX_CONCURRENT_DOWNLOADS` | `2`                                        | Simultaneous jobs; the rest queue                                    |
| `MAX_CONCURRENT_ANALYSES`  | `4`                                        | Simultaneous `/api/analyze` extractions                              |
| `RATE_LIMIT_PER_MINUTE`    | `10`                                       | Per-IP budget for `/api/analyze` and `/api/download` (0 disables)    |
| `MAX_FILE_SIZE`            | `0`                                        | Byte cap per download; `0` means no application limit                |
| `MAX_URL_LENGTH`           | `2048`                                     | Rejected above this length                                           |
| `CORS_ORIGINS`             | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed browser origins                           |
| `YTDLP_SOCKET_TIMEOUT`     | `20`                                       | Per-socket timeout in seconds                                        |
| `YTDLP_RETRIES`            | `3`                                        | Retry count for fragments and downloads                              |
| `YTDLP_ENABLE_REMOTE_COMPONENTS` | `false`                              | Allow yt-dlp to fetch remote EJS components (not needed with `yt-dlp[default]`) |
| `DOWNLOAD_MAX_RETRIES`     | `3`                                        | Bounded retries for transient transfer failures                      |
| `PLAYLIST_MAX_ENTRIES`     | `500`                                      | Maximum playlist entries enumerated during analysis                  |
| `PLAYLIST_METADATA_LIMIT`  | `50`                                       | Above this size playlists keep flat metadata                         |
| `FFMPEG_LOCATION`          | *(empty)*                                  | Folder containing `ffmpeg` & `ffprobe` (or path to `ffmpeg`); empty uses `PATH` |
| `TORRENT_ENABLED`          | `false`                                    | Enable opt-in BitTorrent endpoints                                   |
| `TORRENT_MAX_TORRENT_FILE_SIZE` | `2097152`                             | Max `.torrent` upload size in bytes                                  |
| `TORRENT_MAX_SELECTED_SIZE` | `21474836480`                             | Max combined selected file size in bytes (`0` disables limit)        |
| `TORRENT_MAX_SELECTED_FILES` | `200`                                    | Max files in one torrent / selection                                 |
| `TORRENT_METADATA_TIMEOUT` | `120`                                      | Magnet metadata wait timeout in seconds                              |
| `TORRENT_MAX_CONCURRENT`   | `1`                                        | Concurrent torrent jobs                                              |
| `TORRENT_SEEDING_ENABLED`  | `false`                                    | Upload/seed after completion                                         |

Frontend (`frontend/.env`): `VITE_API_BASE` (default `/api`).

---

## 11. API reference

Full interactive documentation is generated by FastAPI at `/docs` (Swagger UI)
and `/redoc`, with request and response schemas for every endpoint.

| Method   | Path                                | Purpose                                       |
| -------- | ----------------------------------- | --------------------------------------------- |
| `GET`    | `/api/health`                       | API / yt-dlp / FFmpeg availability and load    |
| `POST`   | `/api/analyze`                      | Validate a URL and return real metadata        |
| `POST`   | `/api/download`                     | Queue a download, returns `download_id`        |
| `GET`    | `/api/downloads`                    | In-memory download history                     |
| `GET`    | `/api/download/{id}/status`         | Real progress for one job                      |
| `GET`    | `/api/download/{id}/file`           | Stream the finished file                       |
| `DELETE` | `/api/download/{id}`                | Cancel a running job                           |
| `DELETE` | `/api/history`                      | Clear finished entries (and their files)       |
| `GET`    | `/api/settings`                     | Effective server configuration                 |
| `PATCH`  | `/api/settings`                     | Update non-secret preferences                  |
| `GET`    | `/`, `/docs`, `/redoc`, `/openapi.json` | SPA (when built) and API documentation      |

### `POST /api/analyze`

```bash
curl -X POST http://localhost:8000/api/analyze \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://cdn.example.com/video.mp4"}'
```

```json
{
  "success": true,
  "url": "https://cdn.example.com/video.mp4",
  "source": "Direct link",
  "title": "Example Video",
  "thumbnail": null,
  "duration": null,
  "uploader": null,
  "is_live": false,
  "direct": true,
  "webpage_url": "https://cdn.example.com/video.mp4",
  "formats": [
    {
      "format_id": "direct",
      "label": "Original MP4",
      "kind": "video",
      "ext": "mp4",
      "height": null,
      "fps": null,
      "vcodec": null,
      "filesize": 153600000,
      "has_video": true,
      "has_audio": true,
      "requires_merge": false,
      "recommended": true
    }
  ],
  "options": {
    "video_containers": ["mp4", "mkv", "webm"],
    "audio_containers": ["original", "mp3", "m4a", "opus"],
    "audio_bitrates": [128, 192, 256, 320],
    "ffmpeg_available": true,
    "ffmpeg_hint": null
  },
  "warnings": []
}
```

Unsupported URL:

```json
{
  "success": false,
  "error_code": "UNSUPPORTED_SOURCE",
  "message": "This source is not supported.",
  "request_id": "0f3c1c2a9d4e4a1b"
}
```

### `POST /api/download`

```bash
curl -X POST http://localhost:8000/api/download \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://www.youtube.com/watch?v=…","format_id":"137","media_type":"video","output_format":"mp4"}'
```

```json
{
  "success": true,
  "download_id": "6f1c2f0e9b7d4a6c8e5f1a2b3c4d5e6f",
  "status": "queued",
  "filename": null,
  "poll_url": "/api/download/6f1c2f0e9b7d4a6c8e5f1a2b3c4d5e6f/status"
}
```

Use the `format_id` values returned by `/api/analyze`. `output_format` accepts
`mp4`, `mkv`, `webm`, `mov` for video and `original`, `mp3`, `m4a`, `opus`,
`aac`, `ogg`, `flac`, `wav` for audio. `audio_bitrate` (64–320) only applies to
lossy audio conversions.

### `GET /api/download/{id}/status`

```json
{
  "success": true,
  "download_id": "6f1c2f0e9b7d4a6c8e5f1a2b3c4d5e6f",
  "status": "downloading",
  "progress": 62.4,
  "speed": "4.8 MB/s",
  "speed_bytes": 5033164,
  "eta": 18,
  "downloaded_bytes": 50000000,
  "total_bytes": 80000000,
  "filename": "Example Video - 1080p.mp4",
  "title": "Example Video",
  "source": "YouTube",
  "media_type": "video",
  "output_format": "mp4",
  "quality_label": "1080p MP4",
  "error": null,
  "error_code": null,
  "created_at": "2026-09-25T15:50:09.123456Z",
  "completed_at": null,
  "expires_at": null
}
```

Statuses: `queued`, `analyzing`, `downloading`, `processing`, `completed`,
`failed`, `cancelled`, `expired`.

When a source does not publish a total size, `total_bytes` is `null`,
`progress` stays `0` and the UI shows an indeterminate bar with live bytes and
throughput. Progress is never invented.

The frontend polls this endpoint every 700 ms while a job is active.

### `GET /api/download/{id}/file`

Streams the produced file with `Content-Disposition: attachment` (RFC 6266 /
5987), `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Range
requests are supported. Files are never read fully into memory.

---

## 12. Error codes

Every failure uses the same envelope and never leaks a stack trace:

```json
{ "success": false, "error_code": "MEDIA_UNAVAILABLE", "message": "The media is currently unavailable." }
```

| Code                    | HTTP | Meaning                                                     |
| ----------------------- | ---- | ----------------------------------------------------------- |
| `INVALID_URL`           | 400  | Not a valid `http`/`https` URL                              |
| `BLOCKED_TARGET`        | 400  | Loopback, private, link-local or internal address           |
| `UNSUPPORTED_SOURCE`    | 422  | The extractor has no support for this URL                   |
| `MEDIA_UNAVAILABLE`     | 502  | Removed, region-locked or upstream error                    |
| `PRIVATE_CONTENT`       | 403  | Login, membership or another access control is required     |
| `DRM_PROTECTED`         | 403  | DRM-protected stream - never circumvented                   |
| `FORMAT_UNAVAILABLE`    | 400  | The requested format/container is not offered               |
| `DOWNLOAD_FAILED`       | 502  | Transfer error                                              |
| `PROCESSING_FAILED`     | 500  | FFmpeg merge/remux/conversion failed                        |
| `FFMPEG_UNAVAILABLE`    | 503  | The operation needs FFmpeg, which is not installed          |
| `FILE_NOT_READY`        | 409  | The job has not finished yet                                |
| `FILE_EXPIRED`          | 410  | The temporary file was cleaned up                           |
| `CANCELLED`             | 409  | The job was cancelled (or was already finished)             |
| `JOB_NOT_FOUND`         | 404  | Unknown `download_id`                                       |
| `NOT_FOUND`             | 404  | Unknown route                                               |
| `RATE_LIMITED`          | 429  | Too many requests; includes `retry_after`                   |
| `TOO_LARGE`             | 413  | Exceeds `MAX_FILE_SIZE`                                     |
| `SERVER_ERROR`          | 500  | Unexpected server failure                                   |

---

## 13. Docker

The backend image contains Python 3.12, FFmpeg, FFprobe, Deno (JS runtime), and
`yt-dlp[default]` (which includes `yt-dlp-ejs`). The Docker build verifies
`ffmpeg -version`, `ffprobe -version`, `deno --version`, and the
`yt_dlp`/`yt_dlp_ejs` imports. The frontend is built in its own stage and served
by nginx, which also proxies `/api` to the backend.

```bash
# Optional: create .env first so your values are picked up
cp .env.example .env

docker compose up --build
```

| Service  | URL                            |
| -------- | ------------------------------ |
| Frontend | http://localhost:5173          |
| Backend  | http://localhost:8000          |
| Docs     | http://localhost:8000/docs     |
| Health   | http://localhost:8000/api/health |

Common commands:

```bash
docker compose up -d --build      # start detached
docker compose logs -f backend    # follow logs
docker compose ps                 # status + health
docker compose down               # stop (keeps the volume)
docker compose down -v            # stop and delete temporary media
```

The `downloads` named volume holds temporary media, so files survive a container
restart until `TEMP_FILE_TTL` expires.

Useful overrides (in `.env`, or inline):

```bash
FRONTEND_PORT=8080 BACKEND_PORT=9000 TEMP_FILE_TTL=1800 docker compose up -d
```

Build the images without Compose:

```bash
docker build -t mediafetch-backend  ./backend
docker build -t mediafetch-frontend ./frontend

docker network create mediafetch
docker run -d --name mediafetch-backend --network mediafetch \
  -v mediafetch_downloads:/app/downloads mediafetch-backend
docker run -d --name mediafetch-frontend --network mediafetch \
  -e BACKEND_HOST=mediafetch-backend -p 5173:80 mediafetch-frontend
```

---

## 14. Testing

The unit suite is fully offline - it never downloads real media.

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest                       # 216 tests
pytest -q tests/test_security.py
```

Covered: URL validation and SSRF protection, filename sanitisation and path
traversal, `Content-Disposition` encoding, yt-dlp format parsing and filtering,
download plan construction, job creation/status/cancellation/history,
concurrency limiting, cleanup and orphan sweeping, rate limiting, the health
endpoint, unsupported-source handling, error-code mapping, file serving, and
the whole HTTP contract.

Frontend:

```powershell
cd frontend
npx tsc --noEmit    # typecheck
npm run build       # production bundle
```

Live end-to-end check against a running server (does perform one small real
download):

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --port 8000        # terminal 1
python scripts/smoke_check.py           # terminal 2
```

```
  ✓ GET /api/health — yt-dlp=True ffmpeg=True
  ✓ blocks file:///etc/passwd — INVALID_URL
  ✓ blocks http://127.0.0.1:8000/api/health — BLOCKED_TARGET
  ✓ analyze direct media URL — Direct link · Sample3 · 1 format(s)
  ✓ download completes — Sample3.mp3 · 1693405 bytes
  ✓ file size matches status — 1693405 bytes
  ✓ Content-Disposition is safe
  ...
16 passed, 0 failed, 1 skipped
```

---

## 15. Security model

**SSRF protection** (`app/utils/security.py`)

- Only `http`/`https`; `file:`, `ftp:`, `gopher:`, `data:`, `javascript:` are rejected.
- URLs containing credentials are rejected outright.
- Hostnames and IPs are resolved and every returned address must be globally
  routable; loopback, private, link-local, CGNAT, multicast, reserved and
  unspecified ranges are refused (including IPv4-mapped IPv6 forms such as
  `::ffff:10.0.0.5`).
- Well-known internal names (`localhost`, `*.local`, `*.internal`,
  `metadata.google.internal`, `kubernetes.default`, `*.home.arpa`, …) are refused.
- Single-label hostnames are refused.
- **Every redirect hop is re-validated**, so a public URL cannot bounce the
  server to `127.0.0.1`; redirects are followed manually, with a hard limit.

**Injection and file safety**

- FFmpeg and yt-dlp are invoked through `subprocess` with **argument arrays**;
  `shell=True` is never used for user-controlled data.
- Titles and filenames from remote metadata are sanitised (path components
  removed, control characters stripped, Windows reserved names escaped,
  length capped) and every write goes through `safe_join()`, which refuses to
  leave the download directory.
- `Content-Disposition` is emitted with both an ASCII fallback and an RFC 5987
  `filename*` value.
- The download directory is never exposed as static content.

**Resource protection**

- `MAX_CONCURRENT_DOWNLOADS` bounds parallelism; extra jobs queue.
- `RATE_LIMIT_PER_MINUTE` applies per client IP to `/api/analyze` and
  `/api/download`.
- `MAX_FILE_SIZE` can cap the size of any single download.
- `MAX_URL_LENGTH` bounds the accepted input; the API rejects oversized bodies.
- Files are streamed in 512 KiB chunks and never loaded into memory.

**Logging**

- Structured JSON with a per-request id; only the scheme, host and path are
  logged, never query strings. Cookies, tokens, authorization headers and
  passwords are redacted by key name.
- Stack traces stay on the server; clients get a documented error code.

---

## 16. Known limitations

1. **FFmpeg is required** for merging separate video/audio streams, remuxing
   into a different container, and any audio conversion. Without it, only
   ready-made (muxed) formats and direct files are downloadable. The UI disables
   what it cannot do rather than failing at the end of a long download.
2. **Live streams cannot be recorded.** They can be analysed, and the download
   endpoint returns a clear `UNSUPPORTED_SOURCE` message.
3. **Some sources need a signed-in session.** YouTube increasingly requires
   cookies or a JS runtime, and Instagram/TikTok/Facebook serve some content
   only to logged-in users. MediaFetch does not log in on your behalf, so those
   URLs return `PRIVATE_CONTENT` or `MEDIA_UNAVAILABLE`.
4. **Formats are only as good as the installed yt-dlp.** Keep it updated
   (`pip install -U yt-dlp`); extractors break routinely.
5. **Jobs and history live in memory.** Restarting the backend forgets them, and
   the server cannot scale horizontally without the Redis/Celery change
   described in section 17. Partially-downloaded files are still cleaned up.
6. **Rate limiting and concurrency are per process.** They are not shared
   across multiple workers - run one worker, or move the state to Redis.
7. **DNS rebinding is mitigated, not eliminated.** All resolved addresses are
   validated (and every redirect is re-validated), but the HTTP client resolves
   the hostname again when it connects. Pinning the connection to the validated
   IP would require a custom transport.
8. **Playlists are not expanded.** A playlist URL is analysed as its first entry
   only, with a warning.
9. **DRM-protected and paid content is out of scope by design.**
10. **Subtitles, thumbnails and metadata embedding are not implemented.**
11. **Progress for direct single-stream downloads is scaled to 0–92%** so that
    any post-processing has visible room; the underlying numbers are the real
    transferred bytes.
12. **`X-Forwarded-For` is only trusted from a private/loopback peer** (i.e. a
    local reverse proxy). Behind a CDN, rate limiting sees the proxy address.

---

## 17. Adding Redis / Celery later

The design deliberately isolates every piece that a distributed backend needs to
replace.

**1. Shared analysis cache** - `app/services/cache.py`

`AnalysisCache` exposes `get()`, `put()`, `invalidate()`, `clear()`. Implement the
same four methods against Redis (`SETEX` on the normalised URL, JSON-encoded)
and swap it in `app/deps.py::get_analysis_cache`.

**2. Job store** - `app/services/job_manager.py`

`DownloadJobManager` keeps a `dict[str, DownloadJob]`. Replace it with a Redis
hash per job:

```python
# create_job()      -> HSET job:{id} ...  + LPUSH queue:downloads {id}
# get()             -> HGETALL job:{id}
# _transfer_progress() -> HSET job:{id} progress ...  (or a pub/sub channel)
# expires_at        -> EXPIRE job:{id} TEMP_FILE_TTL
```

The job id is already the primary key, and `to_public()` already produces the
exact payload the API returns.

**3. Worker execution** - `_execute()` is the only blocking method, and it takes
one argument. Point a Celery/RQ task at the same logic:

```python
@app.task
def run_job(job_id: str) -> None:
    manager._execute(manager.get(job_id))
```

Then replace `asyncio.to_thread(self._execute, job)` in `_run()` with
`run_job.delay(job.id)`, and drive status updates from the task's own progress
hooks (they already write to the job object).

**4. Concurrency** - remove the `asyncio.Semaphore` and let the worker pool size
(`--concurrency=N`) enforce `MAX_CONCURRENT_DOWNLOADS`.

**5. Rate limiting** - `SlidingWindowRateLimiter` already exposes
`await limiter.check(key) -> (allowed, retry_after)`. A Redis `ZADD`/`ZREMRANGEBYSCORE`
implementation drops in without touching the call sites.

**6. Shared temporary storage** - the `downloads/` volume must be visible to
every worker: a shared network filesystem, or S3/MinIO with presigned URLs for
`GET /api/download/{id}/file`.

Rule of thumb: if you need more than one API process or more than a couple of
concurrent downloads, do steps 2–4 first.

---

## 18. Deploying later

**Single VM with Docker Compose** (smallest useful deployment)

```bash
git clone <your-repo> && cd mediafetch
cp .env.example .env
# Set real values:
#   CORS_ORIGINS=https://mediafetch.example.com
#   FRONTEND_PORT=80
#   TEMP_FILE_TTL=1800
#   MAX_CONCURRENT_DOWNLOADS=4
#   RATE_LIMIT_PER_MINUTE=20
docker compose up -d --build
```

Then put a TLS-terminating reverse proxy (Caddy, Traefik or nginx) in front of
the frontend container. Because the frontend nginx proxies `/api` itself, the
browser only ever talks to one origin. Terminate TLS at the proxy and forward
`X-Forwarded-For` - MediaFetch trusts that header when the direct peer is the
proxy on the same host.

**Sizing and operational notes**

- Give the host or volume plenty of disk: a 1080p download can be a few hundred
  MB, and merging briefly needs room for both the streams and the output.
- Set a container memory limit of at least ~512 MB; the app itself is light
  because everything streams, but FFmpeg wants headroom.
- Keep `TEMP_FILE_TTL` short on a busy host (900–1800 s).
- Watch disk usage; the cleanup timer runs every `CLEANUP_INTERVAL_SECONDS` and
  also sweeps orphans at startup.
- `/api/health` is the readiness probe; it reports each dependency separately.
- Keep yt-dlp current - rebuild the backend image or
  `docker compose exec backend pip install -U yt-dlp`.
- Products must respect the terms of service and copyright of the sources they
  access; MediaFetch deliberately refuses anything that needs access-control
  circumvention.

**Scaling beyond one machine** - do section 17 first, then run N API replicas
behind a load balancer, M worker replicas, a shared Redis, and shared temporary
storage. Set `RATE_LIMIT_PER_MINUTE` and `MAX_CONCURRENT_DOWNLOADS` per replica
with those multiples in mind.

---

## 19. Troubleshooting

| Symptom | Fix |
| ------- | --- |
| `ffmpeg: command not found`, health shows `"ffmpeg": false` | Install FFmpeg and reopen the terminal, or set `FFMPEG_LOCATION` in `.env`. See section 9. |
| `UNSUPPORTED_SOURCE` for a site you expect to work | Update yt-dlp: `pip install -U yt-dlp`, then restart the backend. |
| `PRIVATE_CONTENT` on YouTube / Instagram / Facebook | The source requires a signed-in session. MediaFetch will not bypass it; use content that is publicly accessible. |
| `MEDIA_UNAVAILABLE` on YouTube | Often a missing JS runtime or changed extractor. Update yt-dlp; check the backend log for the underlying message. |
| Only "Ready-made" formats appear, no 1080p | FFmpeg is missing, so separate video/audio streams cannot be merged. Install it. |
| `[Errno 10048] address already in use` on Windows | Something already listens on port 8000. `netstat -ano \| findstr :8000` then `taskkill /PID <pid> /F`, or use `--port 8001`. |
| Frontend shows "Cannot reach the MediaFetch API" | The backend is not running, or `VITE_API_BASE` points elsewhere. Check `http://localhost:8000/api/health`. |
| `RATE_LIMITED` | Slow down, or raise `RATE_LIMIT_PER_MINUTE` and restart the backend. |
| Download is stuck at `queued` | `MAX_CONCURRENT_DOWNLOADS` slots are busy. Wait, or raise the limit and restart. |
| Log lines raise `UnicodeEncodeError` on Windows | Already handled - logs reconfigure stdout to UTF-8 at startup. |
| PowerShell refuses to activate the venv | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |

---

## License

MIT. See the note at the top of this file about respecting the terms of service
and copyright of the sources you access.

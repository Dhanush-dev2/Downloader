# MediaFetch

**Download video and audio from supported public sources.**

MediaFetch analyses a public media URL, shows the formats that source actually
offers, downloads your selection in a background job with real progress, and
streams the finished file back to your browser. It uses `yt-dlp` (with
`yt-dlp-ejs`) and a streaming HTTP client for transfers, and FFmpeg/FFprobe for
merging, remuxing, and audio conversion.

> **Scope and legality**
> MediaFetch only works with **publicly accessible** media. It does **not**
> bypass DRM, authentication, paywalls, captchas, bot detection, or
> geo-restrictions. You are responsible for respecting the terms of service and
> copyright of anything you download.

---

## Table of contents

1. [Quick Setup – Copy & Paste](#quick-setup--copy--paste)
   - [Prerequisites](#prerequisites)
   - [One-click Windows installation](#one-click-windows-installation)
   - [Linux & macOS dependency installation](#linux--macos-dependency-installation)
   - [Project setup & running locally](#project-setup--running-locally)
2. [Project overview](#project-overview)
3. [Project structure](#project-structure)
4. [Environment variables](#environment-variables)
5. [Deployment (Docker & Render)](#deployment-docker--render)
6. [Testing](#testing)
7. [API reference](#api-reference)
8. [Error codes](#error-codes)
9. [Security model](#security-model)
10. [Known limitations](#known-limitations)
11. [Troubleshooting](#troubleshooting)
12. [License](#license)

---

## Quick Setup – Copy & Paste

Everything you need to install and run MediaFetch locally is in this section.

### Prerequisites

FFmpeg and FFprobe are **system-level executables**, not Python packages — do
not add them to `backend/requirements.txt`. Python and Node packages are
installed automatically from `backend/requirements.txt` and
`frontend/package.json`.

| Dependency | Status | Version / Note | Purpose |
| --- | --- | --- | --- |
| **Git** | Required | Latest stable | Clone the repository |
| **Python** | Required | **3.12+** | FastAPI backend (`backend/pyproject.toml`) |
| **Node.js & npm** | Required | **20+** (Docker uses 22) | React + Vite frontend (`frontend/package.json`) |
| **FFmpeg & FFprobe** | Required | Latest stable | Merging video/audio streams, remuxing, audio conversion, media probing |
| **Deno** | Optional (local) / Preinstalled (Docker) | **2.3+** recommended | JavaScript runtime used by `yt-dlp` EJS for YouTube extraction |
| **Docker Desktop** | Optional | Latest stable | Only needed for containerized local runs or building images |

---
### One-click Windows installation

###Click the copy button in the top-right corner of the code block, open Windows PowerShell, paste the entire block, and press Enter. Wait for all installations and version checks to finish.

Run this single block in **Windows PowerShell** to install all required
dependencies with `winget`, show progress, and verify versions:

```powershell
$ErrorActionPreference = 'Stop'

Write-Host "`n[1/4] Installing Git..." -ForegroundColor Cyan
winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements

Write-Host "`n[2/4] Installing Python 3.12..." -ForegroundColor Cyan
winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements

Write-Host "`n[3/4] Installing Node.js LTS (includes npm)..." -ForegroundColor Cyan
winget install --id OpenJS.NodeJS.LTS -e --accept-package-agreements --accept-source-agreements

Write-Host "`n[4/4] Installing FFmpeg (includes FFprobe)..." -ForegroundColor Cyan
winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements

Write-Host "`n=== IMPORTANT ===" -ForegroundColor Yellow
Write-Host "If any command below is not found, close and reopen PowerShell (or VS Code terminal) so PATH reloads." -ForegroundColor Yellow

Write-Host "`nVerifying installed versions..." -ForegroundColor Cyan
foreach ($check in @(
    @{ Name = 'Git';     Cmd = { git --version } },
    @{ Name = 'Python';  Cmd = { python --version } },
    @{ Name = 'Node.js'; Cmd = { node --version } },
    @{ Name = 'npm';     Cmd = { npm --version } },
    @{ Name = 'FFmpeg';  Cmd = { ffmpeg -version | Select-Object -First 1 } },
    @{ Name = 'FFprobe'; Cmd = { ffprobe -version | Select-Object -First 1 } }
)) {
    try {
        $out = & $check.Cmd
        Write-Host "[OK] $($check.Name): $out" -ForegroundColor Green
    } catch {
        Write-Host "[RESTART TERMINAL] $($check.Name) not on current PATH yet." -ForegroundColor Yellow
    }
}
```

> **Restart your terminal** after installation so the updated `PATH` takes
> effect, then confirm `ffmpeg -version` and `ffprobe -version` both print
> version info.

**Optional Windows tools (only if you need them):**

```powershell
# Optional: Deno JS runtime for local YouTube EJS extraction (already included in Docker)
winget install --id DenoLand.Deno -e

# Optional: Docker Desktop for containerized runs
winget install --id Docker.DockerDesktop -e
```

---

### Linux & macOS dependency installation

**Debian / Ubuntu:**

```bash
sudo apt update && sudo apt install -y git python3 python3-venv python3-pip ffmpeg curl
# Node.js 22 LTS (if your distro packages an older version):
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt install -y nodejs
git --version && python3 --version && node --version && npm --version && ffmpeg -version | head -n 1 && ffprobe -version | head -n 1
```

**Fedora:**

```bash
sudo dnf install -y git python3 python3-pip nodejs npm ffmpeg-free
```

**Arch Linux:**

```bash
sudo pacman -S --needed git python python-pip nodejs npm ffmpeg
```

**macOS (Homebrew):**

```bash
brew install git python@3.12 node ffmpeg
git --version && python3 --version && node --version && npm --version && ffmpeg -version | head -n 1 && ffprobe -version | head -n 1
```

*(Optional)* Install Deno locally for YouTube EJS extraction:

```bash
brew install deno                                    # macOS
# or: curl -fsSL https://deno.land/install.sh | sh   # Linux
```

---

### Project setup & running locally

If you already cloned the repo, skip the `git clone` line.

#### Windows PowerShell

**1. Clone and install dependencies (run once):**

```powershell
git clone https://github.com/Dhanush-dev2/Downloader.git
cd Downloader

# Create .env from example (optional — all values have defaults)
Copy-Item .env.example .env

# Backend setup
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
deactivate

# Frontend setup
cd ..\frontend
npm install
cd ..
```

> If PowerShell blocks script execution when activating `.venv`, run:
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`

**2. Start the backend (Terminal 1):**

```powershell
cd Downloader\backend
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 8000
```

**3. Start the frontend (Terminal 2):**

```powershell
cd Downloader\frontend
npm run dev
```

#### Linux / macOS

**1. Clone and install dependencies (run once):**

```bash
git clone https://github.com/Dhanush-dev2/Downloader.git
cd Downloader

# Create .env from example (optional — all values have defaults)
cp .env.example .env

# Backend setup
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
deactivate

# Frontend setup
cd ../frontend
npm install
cd ..
```

**2. Start the backend (Terminal 1):**

```bash
cd Downloader/backend
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

**3. Start the frontend (Terminal 2):**

```bash
cd Downloader/frontend
npm run dev
```

#### Local URLs

| Service | URL |
| --- | --- |
| Frontend (Vite dev server) | http://localhost:5173 |
| Backend API | http://localhost:8000 |
| Health check | http://localhost:8000/api/health |
| Swagger UI | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |

During local development, Vite automatically proxies `/api` requests to
`http://127.0.0.1:8000` (see `frontend/vite.config.ts`).

---

## Project overview

**Core capabilities**

- Validates every URL before analysis (SSRF guard + redirect re-validation).
- Streams direct media links (`.mp4`, `.webm`, `.mkv`, `.mov`, `.m4v`, `.mp3`,
  `.m4a`, `.wav`, `.ogg`, `.flac`, …) over HTTP with chunked writes.
- Uses `yt-dlp[default]` (with `yt-dlp-ejs` and Deno when available) for
  public platforms, plus generic webpage media discovery and HLS/DASH manifests.
- Supports single-item downloads, playlists (select individual tracks or all),
  and opt-in BitTorrent downloads (`TORRENT_ENABLED=true`).
- Runs background jobs with live progress, throughput, ETA, cancellation,
  bounded retries, and TTL-based automatic file cleanup.
- Uses FFmpeg/FFprobe for stream merging, remuxing, and audio conversion
  (`mp3`, `m4a`, `opus`, `aac`, `ogg`, `flac`, `wav`) — never via `shell=True`.
- Includes a React 19 + TypeScript + Tailwind CSS v4 web UI.

**Architecture**

```text
Browser (React + TypeScript + Tailwind)
   │  fetch /api/*
   ▼
FastAPI REST API
   │
   ├── Media Analyzer ──► Direct HTTP probe ──► Direct media file?
   │                  └─► yt-dlp (+ EJS/Deno) ──► formats / playlist entries
   │
   ├── Job Manager (queue, concurrency, progress, cancel, expiry)
   │        ├── Downloader ──► yt-dlp / HTTP client
   │        │             └──► FFmpeg & FFprobe (merge, remux, convert)
   │        └── Torrent Engine (opt-in, libtorrent)
   │
   └── Temporary storage (downloads/<job-id>/) ──► StreamingResponse
```

---

## Project structure

```text
Downloader/
├── backend/
│   ├── app/
│   │   ├── main.py                 FastAPI app, lifespan, static frontend mount
│   │   ├── config.py               Pydantic settings (reads .env)
│   │   ├── deps.py                 Service singletons (passes resolved FFmpeg/FFprobe dir to yt-dlp)
│   │   ├── logging_config.py       Structured JSON logging + secret redaction
│   │   ├── middleware.py           Request IDs, access logs, client IP
│   │   ├── api/                    health, analyze, downloads, playlists, torrents, settings
│   │   ├── models/                 Pydantic schemas + domain models
│   │   ├── services/               analyzer, ytdlp_service, direct_downloader, ffmpeg_service,
│   │   │                           downloader, job_manager, torrent_engine, cleanup, cache, diagnostics
│   │   └── utils/                  security, filenames, errors, media, rate_limit, torrents
│   ├── scripts/smoke_check.py      Live end-to-end check against a running API
│   ├── tests/                      480 offline unit & integration tests
│   ├── Dockerfile                  Python 3.12 + FFmpeg + FFprobe + Deno + yt-dlp[default]
│   ├── pyproject.toml              pytest & ruff configuration
│   └── requirements.txt            Python dependencies (no FFmpeg pip package)
├── frontend/
│   ├── src/                        React components, pages, hooks, contexts, API client, types
│   ├── Dockerfile                  Node 22 build stage + nginx 1.27 runtime stage
│   ├── nginx.conf.template         SPA serving + /api reverse proxy
│   ├── package.json                Frontend dependencies & scripts
│   ├── vite.config.ts              Dev server (:5173) + /api proxy to :8000
│   └── .env.example                Optional build-time frontend env example
├── .env.example                    Backend & Docker Compose env example
├── docker-compose.yml              Full-stack local Docker setup
└── README.md
```

---

## Environment variables

Every variable has a usable default, so **no variable is strictly required** to
run locally. Copy `.env.example` to `.env` in the repository root to customize
backend settings (never commit real secrets or tokens).

### Backend (`.env`, copied from `.env.example`)

| Variable | Default / Placeholder | Purpose |
| --- | --- | --- |
| `APP_NAME` | `MediaFetch` | Application name shown in API/UI |
| `APP_HOST` | `0.0.0.0` | Host interface used by `python -m app.main` |
| `APP_PORT` | `8000` | Port used by `python -m app.main` |
| `LOG_LEVEL` | `INFO` | `CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`, or `TRACE` |
| `DEBUG` | `false` | Human-readable logs instead of JSON when `true` |
| `DOWNLOAD_DIR` | `./downloads` | Temporary storage directory (relative to project root) |
| `TEMP_FILE_TTL` | `3600` | Seconds before finished/failed files expire |
| `CLEANUP_INTERVAL_SECONDS` | `300` | How often expired jobs are swept |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Maximum simultaneous downloads (1–16) |
| `MAX_CONCURRENT_ANALYSES` | `4` | Maximum simultaneous `/api/analyze` requests (1–32) |
| `RATE_LIMIT_PER_MINUTE` | `10` | Per-IP rate limit for analyze/download (`0` disables) |
| `MAX_FILE_SIZE` | `0` | Max output file size in bytes (`0` = no app limit) |
| `MAX_URL_LENGTH` | `2048` | Max accepted URL length (32–8192) |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed browser origins |
| `YTDLP_SOCKET_TIMEOUT` | `20` | `yt-dlp` socket timeout in seconds (5–120) |
| `YTDLP_RETRIES` | `3` | `yt-dlp` fragment/extractor retry count (0–10) |
| `YTDLP_ENABLE_REMOTE_COMPONENTS` | `false` | Allow `yt-dlp` to fetch remote EJS components (not needed with `yt-dlp[default]`) |
| `DOWNLOAD_MAX_RETRIES` | `3` | Bounded retries for transient transfer failures (0–6) |
| `PLAYLIST_MAX_ENTRIES` | `500` | Max playlist entries enumerated during analysis (1–5000) |
| `PLAYLIST_METADATA_LIMIT` | `50` | Above this size playlists keep cheap flat metadata (0–500) |
| `FFMPEG_LOCATION` | *(empty)* | Optional path to folder containing `ffmpeg` & `ffprobe` (or path to the `ffmpeg` binary); empty auto-detects via `PATH` |
| `TORRENT_ENABLED` | `false` | Enable opt-in BitTorrent endpoints |
| `TORRENT_MAX_TORRENT_FILE_SIZE` | `2097152` | Max `.torrent` upload size in bytes |
| `TORRENT_MAX_SELECTED_SIZE` | `21474836480` | Max combined selected file size in bytes (`0` disables) |
| `TORRENT_MAX_SELECTED_FILES` | `200` | Max files in one torrent and one selection |
| `TORRENT_METADATA_TIMEOUT` | `120` | Magnet metadata wait timeout in seconds (5–1800) |
| `TORRENT_MAX_CONCURRENT` | `1` | Max simultaneous torrent jobs (1–8) |
| `TORRENT_SEEDING_ENABLED` | `false` | Seed after completion (off by default) |

### Frontend (`frontend/.env`, copied from `frontend/.env.example`)

| Variable | Default / Placeholder | Purpose |
| --- | --- | --- |
| `VITE_API_BASE` | `/api` | Build-time API base URL. Leave unset when using Vite proxy, nginx proxy, or FastAPI static mount; set e.g. `https://api.example.com/api` only for cross-origin deployments |
| `VITE_BACKEND_URL` | `http://127.0.0.1:8000` | Dev-only proxy target read by `frontend/vite.config.ts` |

### Docker Compose overrides (`docker-compose.yml`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `BACKEND_PORT` | `8000` | Host port mapped to backend container port `8000` |
| `FRONTEND_PORT` | `5173` | Host port mapped to frontend nginx port `80` |
| `BACKEND_HOST` | `backend` | Upstream backend hostname used by `frontend/nginx.conf.template` |

---

## Deployment (Docker & Render)

### Production image contents

`backend/Dockerfile` (`python:3.12-slim`) automatically installs and verifies:

- **FFmpeg & FFprobe** via `apt-get install -y --no-install-recommends ffmpeg` (no duplicate install; both `ffmpeg -version` and `ffprobe -version` are verified at build time)
- **Deno** copied from `denoland/deno:bin` to `/usr/local/bin/deno` (`deno --version` verified at build time)
- **`yt-dlp[default]>=2025.11.12`** (includes **`yt-dlp-ejs`**; both imports are verified at build time)
- Runs as unprivileged user `mediafetch` (UID/GID `10001`), with `/app/downloads` declared as a volume and `/api/health` configured as the Docker health check.

### Docker Compose (local or single VM)

```bash
cp .env.example .env            # optional: customize CORS_ORIGINS, limits, ports
docker compose up --build       # build & start in foreground
```

Useful commands:

```bash
docker compose up -d --build    # run detached
docker compose ps               # check container health
docker compose logs -f backend  # follow backend logs
docker compose down             # stop (keeps downloads volume)
docker compose down -v          # stop and delete downloads volume
```

Or build the backend image directly and verify bundled tools:

```bash
docker build -t mediafetch-backend ./backend
docker run --rm mediafetch-backend ffmpeg -version
docker run --rm mediafetch-backend ffprobe -version
docker run --rm mediafetch-backend deno --version
```

### Render deployment (Docker)

There is no `render.yaml` in this repository; configure the Render Web Service
directly against `backend/Dockerfile`:

1. Create a **New Web Service** connected to `https://github.com/Dhanush-dev2/Downloader`.
2. Choose **Docker** as the runtime:
   - **Root Directory:** `backend`
   - **Dockerfile Path:** `Dockerfile` (or leave Root Directory blank and set `backend/Dockerfile`)
3. Set **Health Check Path** to `/api/health`.
4. Set environment variables in Render (placeholders only):
   - `CORS_ORIGINS=https://your-frontend.example.com`
   - `DOWNLOAD_DIR=/app/downloads`
   - `TEMP_FILE_TTL=1800`
   - `MAX_CONCURRENT_DOWNLOADS=2`
   - `RATE_LIMIT_PER_MINUTE=10`
   - Leave `FFMPEG_LOCATION` empty — FFmpeg and FFprobe are already on `/usr/bin` in the Docker image and auto-detected.
5. Deploy. Render listens on the port exposed by `backend/Dockerfile` (`8000`). Confirm `GET /api/health` returns `"ffmpeg": true`, `"ffprobe": true`, and `"yt_dlp": true`.

---

## Testing

The backend test suite is fully offline (480 tests across 15 files, including
FFmpeg/FFprobe detection, YouTube error classification, SSRF checks, playlists,
and torrents). The real FFmpeg merge/remux/MP3 test runs when `ffmpeg` and
`ffprobe` are installed and skips automatically otherwise.

**Windows PowerShell:**

```powershell
# Backend tests
cd backend
.\.venv\Scripts\Activate.ps1
pytest

# Frontend typecheck & production build
cd ..\frontend
npm run typecheck
npm run build
```

**Linux / macOS:**

```bash
# Backend tests
cd backend
source .venv/bin/activate
pytest

# Frontend typecheck & production build
cd ../frontend
npm run typecheck
npm run build
```

**Live smoke check (performs a small real download against a running API):**

```bash
cd backend
python scripts/smoke_check.py
```

---

## API reference

Interactive schemas are served at `/docs` (Swagger UI) and `/redoc`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | API, `yt-dlp`, `ffmpeg`, `ffprobe`, storage, and warning status |
| `POST` | `/api/analyze` | Validate URL and return metadata & real available formats |
| `POST` | `/api/download` | Queue a single-item download (`download_id`) |
| `GET` | `/api/downloads` | List in-memory download history |
| `GET` | `/api/download/{download_id}/status` | Live job progress, speed, ETA, and errors |
| `GET` | `/api/download/{download_id}/file` | Stream the completed file (supports Range requests) |
| `DELETE` | `/api/download/{download_id}` | Cancel an active job |
| `DELETE` | `/api/history` | Clear finished history entries and their files |
| `POST` | `/api/playlist/download` | Queue selected (or all) playlist tracks |
| `GET` | `/api/playlist/{playlist_id}/status` | Playlist & per-track progress |
| `DELETE` | `/api/playlist/{playlist_id}` | Cancel a playlist job |
| `POST` | `/api/torrent/metadata` | Inspect magnet link metadata (when `TORRENT_ENABLED=true`) |
| `POST` | `/api/torrent/metadata/file` | Inspect uploaded `.torrent` metadata |
| `POST` | `/api/torrent/download` | Queue selected files from a magnet link |
| `POST` | `/api/torrent/download/file` | Queue selected files from an uploaded `.torrent` |
| `GET` | `/api/torrent/{download_id}/status` | Live torrent status |
| `POST` | `/api/torrent/{download_id}/pause` | Pause a torrent job |
| `POST` | `/api/torrent/{download_id}/resume` | Resume a torrent job |
| `DELETE` | `/api/torrent/{download_id}` | Cancel a torrent job |
| `GET` | `/api/torrent/{download_id}/files/{file_index}` | Download a completed file from a torrent job |
| `GET` / `PATCH` | `/api/settings` | Read server config / update client preferences |

---

## Error codes

All error responses return `{ "success": false, "error_code": "...", "message": "..." }` with no tracebacks leaked.

| Code | HTTP | Meaning |
| --- | --- | --- |
| `INVALID_URL` | 400 | Malformed or non-`http`/`https` URL |
| `BLOCKED_TARGET` | 400 | Loopback, private, link-local, or internal address |
| `FORMAT_UNAVAILABLE` | 400 | Requested format or container is not available |
| `PRIVATE_CONTENT` | 403 | Private, login-required, members-only, or age-restricted content |
| `DRM_PROTECTED` | 403 | DRM-protected stream (never bypassed) |
| `JOB_NOT_FOUND` | 404 | Unknown `download_id` |
| `NOT_FOUND` | 404 | Unknown route |
| `FILE_NOT_READY` | 409 | Download has not completed yet |
| `CANCELLED` | 409 | Job was cancelled |
| `FILE_EXPIRED` | 410 | Temporary file expired and was deleted |
| `TOO_LARGE` | 413 | Exceeds `MAX_FILE_SIZE` |
| `UNSUPPORTED_SOURCE` | 422 | Unsupported site or no downloadable media found |
| `RATE_LIMITED` | 429 | Rate limited by MediaFetch or upstream HTTP 429 |
| `BUSY` | 429 | Server concurrency limit reached |
| `PROCESSING_FAILED` | 500 | FFmpeg merge/remux/conversion failed |
| `SERVER_ERROR` | 500 | Unexpected server error |
| `MEDIA_UNAVAILABLE` | 502 | Removed, geo-blocked, or unavailable upstream |
| `DOWNLOAD_FAILED` | 502 | Transfer failed |
| `FFMPEG_UNAVAILABLE` | 503 | Operation requires FFmpeg, which was not found |
| `PLATFORM_RESTRICTED` | 503 | Temporary upstream anti-bot / verification challenge |

---

## Security model

- **SSRF protection (`app/utils/security.py`):** Allows only `http`/`https`, rejects embedded credentials, resolves hostnames to block private/loopback/link-local/CGNAT/reserved ranges and internal names, and re-validates every redirect hop.
- **No shell injection:** FFmpeg, FFprobe, and `yt-dlp` run via argument arrays (`shell=False`).
- **Safe filenames & paths:** Remote titles are sanitised, writes are constrained with `safe_join()`, and downloads are served with RFC 6266 / 5987 `Content-Disposition` headers and `X-Content-Type-Options: nosniff`.
- **Logging:** Structured JSON with request IDs; query strings and secret-like keys are redacted.

---

## Known limitations

- **Jobs and history are stored in memory** (restarting the backend clears them; orphan files are swept on startup).
- **Rate limiting and concurrency limits are per process.**
- **Live streams** can be analysed but not recorded.
- **Cloud IP restrictions:** Shared datacenter IPs (such as Render) may trigger YouTube anti-bot verification (`PLATFORM_RESTRICTED`), even with Deno + `yt-dlp-ejs` enabled. MediaFetch does not bypass these checks or use browser cookies.
- **DRM-protected and private authenticated media** are intentionally out of scope.
- **DNS rebinding** is mitigated by resolution and redirect validation, not fully eliminated via IP pinning.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| **FFmpeg not found** (`"ffmpeg": false` in `/api/health`) | Install FFmpeg (see [Quick Setup](#quick-setup--copy--paste)), **restart your terminal**, and run `ffmpeg -version`. Alternatively set `FFMPEG_LOCATION` in `.env` to the folder containing `ffmpeg.exe` / `ffmpeg`. |
| **FFprobe not found** (`"ffprobe": false` or warning in `/api/health`) | Install the full FFmpeg package (not a standalone `ffmpeg`-only binary). On Windows run `winget install --id Gyan.FFmpeg -e` and restart your terminal; on Linux run `sudo apt install -y ffmpeg`. Verify with `ffprobe -version`. If using `FFMPEG_LOCATION`, make sure `ffprobe` is in the same folder. |
| **Port already in use** (`8000` or `5173`) | Vite uses `strictPort: true` on `5173`. Stop the conflicting process or change the backend port (`uvicorn app.main:app --reload --port 8001` and set `VITE_BACKEND_URL=http://127.0.0.1:8001`). On Windows: `netstat -ano \| findstr :8000` then `taskkill /PID <pid> /F`. |
| **Missing environment variables / `.env` not loaded** | Copy `.env.example` to `.env` in the repo root (all variables have defaults, so missing `.env` will not crash startup). Restart the backend after editing `.env`. Check `GET /api/health` for any `FFMPEG_LOCATION` warnings. |
| **Backend connection failures** ("Cannot reach the MediaFetch API") | Confirm the backend is running on port `8000` and `http://localhost:8000/api/health` returns JSON. For cross-origin deployments, check `CORS_ORIGINS` (backend) and `VITE_API_BASE` (frontend build-time). |
| **YouTube extraction restrictions** (`PLATFORM_RESTRICTED` or `RATE_LIMITED`) | `PLATFORM_RESTRICTED` (HTTP 503) means YouTube returned an anti-bot challenge — this is common on shared cloud IPs (e.g. Render) and is temporary. `RATE_LIMITED` (HTTP 429) means too many requests; wait and retry. Ensure `yt-dlp[default]` (`yt-dlp-ejs`) is up to date (`pip install -U "yt-dlp[default]"`) and Deno is installed locally (already built into Docker). |
| **PowerShell blocks `.venv\Scripts\Activate.ps1`** | Run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal before activating the venv. |
| **Only muxed formats appear, no 1080p** | FFmpeg is missing, so separate video and audio streams cannot be merged. Install FFmpeg and verify `/api/health` shows `"ffmpeg": true`. |

---

## License

MIT. See the scope and legality notice at the top of this README.

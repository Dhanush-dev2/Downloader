# syntax=docker/dockerfile:1
#
# MediaFetch backend image.
#
# Contains everything the downloader needs:
#   * Python 3.12
#   * FFmpeg + FFprobe (merging, remuxing, audio conversion)
#   * Deno (JavaScript runtime for yt-dlp EJS YouTube extraction)
#   * yt-dlp[default] (installed from requirements.txt, includes yt-dlp-ejs)
#
# The temporary media directory is declared as a volume so finished downloads
# survive a container restart until their TTL expires.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DOWNLOAD_DIR=/app/downloads

# Deno is the JavaScript runtime yt-dlp discovers on PATH for EJS challenges.
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

# FFmpeg is a hard requirement for stream merging and format conversion.
# `curl` is only used by the container health check.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && chmod 0755 /usr/local/bin/deno \
    && ffmpeg -version | head -n 1 \
    && ffprobe -version | head -n 1 \
    && deno --version | head -n 1

WORKDIR /app

# Dependencies first so application edits do not invalidate the pip layer.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && python -c "import importlib.metadata, yt_dlp, yt_dlp_ejs; print('yt-dlp', yt_dlp.version.__version__, 'yt-dlp-ejs', importlib.metadata.version('yt-dlp-ejs'))"

COPY pyproject.toml ./
COPY app ./app
COPY scripts ./scripts

# Run as an unprivileged user, but own the download directory.
RUN groupadd --gid 10001 mediafetch \
    && useradd --uid 10001 --gid mediafetch --create-home --shell /usr/sbin/nologin mediafetch \
    && mkdir -p /app/downloads \
    && chown -R mediafetch:mediafetch /app

USER mediafetch

VOLUME ["/app/downloads"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

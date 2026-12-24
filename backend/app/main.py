"""MediaFetch API entry point.

Run locally with::

    uvicorn app.main:app --reload --port 8000

Interactive documentation is served at ``/docs`` (Swagger UI) and ``/redoc``.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import api_router
from app.config import PROJECT_ROOT, settings
from app.deps import (
    get_cleanup_service,
    get_ffmpeg_service,
    get_job_manager,
    get_ytdlp_service,
)
from app.logging_config import configure_logging
from app.middleware import RequestContextMiddleware
from app.services.diagnostics import log_startup_report
from app.utils.errors import register_exception_handlers

configure_logging(settings.log_level, json_output=not settings.debug)
logger = logging.getLogger("mediafetch")

DESCRIPTION = """
MediaFetch analyses and downloads **public** media from sources supported by the
installed `yt-dlp`, plus direct HTTP(S) links to media files.

**It does not** circumvent DRM, authentication, paywalls, captchas or any other
access control, and it never touches private content.

### Typical flow

1. `POST /api/analyze` with a URL - returns real metadata and the available formats.
2. `POST /api/download` with a `format_id` from step 1 - returns a `download_id` immediately.
3. Poll `GET /api/download/{download_id}/status` for real progress.
4. `GET /api/download/{download_id}/file` to stream the finished file.
5. `DELETE /api/download/{download_id}` to cancel at any point.
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Validate the environment, prepare storage and start background tasks."""
    settings.ensure_directories()

    errors, warnings = log_startup_report(
        settings, get_ytdlp_service(), get_ffmpeg_service()
    )
    app.state.startup_errors = errors
    app.state.startup_warnings = warnings

    cleanup = get_cleanup_service()
    # Remove anything a previous crash left behind.
    orphans = cleanup.sweep_orphans()
    if orphans:
        logger.info("removed leftover files from a previous run", extra={"count": orphans})
    await cleanup.start()

    logger.info(
        "MediaFetch API ready",
        extra={
            "operation": "startup",
            "status": "ok" if not errors else "degraded",
            "download_dir": str(settings.download_dir),
            "max_concurrent_downloads": settings.max_concurrent_downloads,
        },
    )

    try:
        yield
    finally:
        await cleanup.stop()
        await get_job_manager().shutdown()
        logger.info("MediaFetch API stopped", extra={"operation": "shutdown"})


app = FastAPI(
    title="MediaFetch API",
    description=DESCRIPTION,
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    contact={"name": "MediaFetch"},
    license_info={"name": "MIT"},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Content-Disposition"],
    max_age=600,
)
app.add_middleware(RequestContextMiddleware)

register_exception_handlers(app)

app.include_router(api_router, prefix="/api")


# Serve the built frontend when it exists (the Docker image ships it).
# When it does, it owns `/` so the SPA loads; otherwise a small JSON banner
# describes the API-only deployment.
_frontend_dist = PROJECT_ROOT / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(_frontend_dist), html=True), name="frontend")
else:

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        """Service banner for API-only deployments."""
        return {
            "name": settings.app_name,
            "version": __version__,
            "docs": "/docs",
            "redoc": "/redoc",
            "health": "/api/health",
        }


def main() -> None:  # pragma: no cover - convenience entry point
    """Run the API with uvicorn (``python -m app.main``)."""
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=settings.debug,
        log_config=None,
    )


if __name__ == "__main__":  # pragma: no cover
    main()

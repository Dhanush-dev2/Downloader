"""HTTP routers for the MediaFetch API."""

from fastapi import APIRouter

from app.api import (
    analyze,
    downloads,
    health,
    playlists,
    torrents,
    settings as settings_api,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(analyze.router)
api_router.include_router(downloads.router)
api_router.include_router(playlists.router)
api_router.include_router(torrents.router)
api_router.include_router(settings_api.router)

__all__ = ["api_router"]

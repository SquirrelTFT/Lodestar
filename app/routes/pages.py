"""Plain pages that are not part of the single-page app: the privacy page and robots.txt."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, PlainTextResponse

router = APIRouter()

_STATIC = Path(__file__).resolve().parent.parent / "static"

ROBOTS = "User-agent: *\nDisallow: /api\nDisallow: /overlay\nDisallow: /auth\n"


@router.get("/privacy", include_in_schema=False)
async def privacy() -> FileResponse:
    return FileResponse(_STATIC / "privacy.html", media_type="text/html")


@router.get("/robots.txt", include_in_schema=False)
async def robots() -> PlainTextResponse:
    return PlainTextResponse(ROBOTS)

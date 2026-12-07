"""Serve the built SPA from the same origin as the API."""

from typing import TYPE_CHECKING

from anyio import Path as AsyncPath
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from plyforge.api.deps import get_services
from plyforge.models import InstanceSettings

if TYPE_CHECKING:
    from pathlib import Path

# Paths the SPA never owns, so a typo there gets a 404 rather than index.html.
SERVER_PREFIXES = ("api/", "auth/", "worker/", "healthz")


NOINDEX_META = '<meta name="robots" content="noindex" />'


def install(app: FastAPI, web_dir: Path | None) -> None:
    @app.get("/robots.txt", include_in_schema=False)
    async def robots(request: Request) -> PlainTextResponse:
        allow = await _allow_search_engines(request)
        return PlainTextResponse(
            "User-agent: *\n" + ("Allow: /\n" if allow else "Disallow: /\n"),
            headers={"Cache-Control": "no-store"},
        )

    if web_dir is None:
        return
    directory = web_dir.resolve()
    index = directory / "index.html"
    app.mount("/assets", StaticFiles(directory=web_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str, request: Request) -> Response:
        if path.startswith(SERVER_PREFIXES):
            raise HTTPException(404)
        candidate = await AsyncPath(directory / path).resolve()
        if candidate != index and candidate.is_relative_to(directory) and await candidate.is_file():
            return FileResponse(candidate)
        headers = {"Cache-Control": "no-store"}
        if await _allow_search_engines(request):
            html = await AsyncPath(index).read_text(encoding="utf-8")
            return HTMLResponse(html.replace(NOINDEX_META, ""), headers=headers)
        return FileResponse(index, headers=headers)


async def _allow_search_engines(request: Request) -> bool:
    async with get_services(request).database.session() as db:
        return (await db.get_one(InstanceSettings, 1)).allow_search_engines

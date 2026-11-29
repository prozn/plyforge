"""Serve the built SPA from the same origin as the API."""

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

if TYPE_CHECKING:
    from pathlib import Path

# Paths the SPA never owns, so a typo there gets a 404 rather than index.html.
SERVER_PREFIXES = ("api/", "auth/", "worker/", "healthz")


def install(app: FastAPI, web_dir: Path) -> None:
    index = web_dir / "index.html"
    app.mount("/assets", StaticFiles(directory=web_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith(SERVER_PREFIXES):
            raise HTTPException(404)
        candidate = (web_dir / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(web_dir.resolve()):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

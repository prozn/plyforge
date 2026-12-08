"""HTTP protections shared by the member API and the Public view."""

from typing import TYPE_CHECKING

from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.requests import Request

from plyforge.api.deps import API_PREFIX, Viewer, admits_public_read, get_services, sign_in_required
from plyforge.auth import COOKIE
from plyforge.problems import problem_response

if TYPE_CHECKING:
    from fastapi import FastAPI
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ApiAccessMiddleware:
    """Answers 401 to requests with no credential on a closed instance, before routing
    or parsing can answer 404 or 422. A request with an invalid credential passes here;
    the route's dependencies reject it. Also keeps API responses out of caches."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not (
            scope["path"].startswith(API_PREFIX) or scope["path"] in {"/api/v1", "/api/docs"}
        ):
            await self.app(scope, receive, send)
            return

        async def private_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
            await send(message)

        request = Request(scope)
        scheme, _, _ = request.headers.get("authorization", "").partition(" ")
        if (
            not request.cookies.get(COOKIE)
            and scheme.lower() != "bearer"
            and not await _admit_anonymous_request(request)
        ):
            # Routing and parsing can reject a request before dependencies run.
            problem = sign_in_required()
            await problem_response(problem.body)(scope, receive, private_response)
            return
        await self.app(scope, receive, private_response)


async def _admit_anonymous_request(request: Request) -> bool:
    async with get_services(request).database.session() as db:
        return await admits_public_read(request, db)


def install_api_docs(app: FastAPI) -> None:
    schema_url = "/api/v1/openapi.json"

    @app.get(schema_url, include_in_schema=False)
    async def openapi(_: Viewer) -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get("/api/docs", include_in_schema=False)
    async def docs(_: Viewer) -> HTMLResponse:
        return get_swagger_ui_html(openapi_url=schema_url, title="Plyforge API")

"""HTTP protections shared by the member API and the Public view."""

from typing import TYPE_CHECKING

from starlette.datastructures import MutableHeaders
from starlette.requests import Request

from plyforge.api.deps import API_PREFIX, get_services, sign_in_required
from plyforge.auth import COOKIE
from plyforge.models import InstanceSettings
from plyforge.problems import problem_response

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ApiAccessMiddleware:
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
            and (request.method != "GET" or not await _public_view_is_open(request))
        ):
            # Routing and parsing can reject a request before dependencies run.
            problem = sign_in_required()
            await problem_response(problem.body)(scope, receive, private_response)
            return
        await self.app(scope, receive, private_response)


async def _public_view_is_open(request: Request) -> bool:
    async with get_services(request).database.session() as db:
        return (await db.get_one(InstanceSettings, 1)).public_view

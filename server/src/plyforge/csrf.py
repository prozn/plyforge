"""Reject unsafe requests that a browser could forge with the session cookie."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from plyforge.problems import ProblemDetail, problem_response

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

HEADER = "x-plyforge-csrf"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class CsrfMiddleware:
    """Unsafe requests must carry `X-Plyforge-CSRF: 1`.

    A cross-site form can't set a custom header, and with no CORS a cross-site
    script can't either. Bearer requests carry no ambient credential, so they
    skip the check, as does the worker protocol.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self._forgeable(scope):
            headers = dict(scope["headers"])
            if headers.get(HEADER.encode()) != b"1":
                status = HTTPStatus.FORBIDDEN
                body = ProblemDetail(
                    type="csrf-header-missing",
                    title=status.phrase,
                    status=status,
                    detail="Unsafe requests must send the header X-Plyforge-CSRF: 1.",
                )
                await problem_response(body)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    @staticmethod
    def _forgeable(scope: Scope) -> bool:
        if scope["method"] in SAFE_METHODS or scope["path"].startswith("/worker/"):
            return False
        authorization = dict(scope["headers"]).get(b"authorization", b"")
        return not authorization.lower().startswith(b"bearer ")

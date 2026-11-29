"""RFC 9457 problem details for every error the HTTP API returns."""

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastapi import FastAPI, Request

logger = logging.getLogger(__name__)

MEDIA_TYPE = "application/problem+json"


class ProblemDetail(BaseModel):
    """An error, as RFC 9457 problem details. `type` names the kind of problem."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None


class ValidationIssue(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ValidationProblemDetail(ProblemDetail):
    errors: list[ValidationIssue]


class Problem(Exception):  # named after the RFC 9457 concept it carries
    """Raise to answer with problem details."""

    def __init__(
        self,
        status: HTTPStatus,
        type_: str = "about:blank",
        detail: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail or status.phrase)
        self.body = ProblemDetail(type=type_, title=status.phrase, status=status, detail=detail)
        self.headers = headers


def problem_response(body: ProblemDetail, headers: Mapping[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status_code=body.status,
        media_type=MEDIA_TYPE,
        headers=headers,
    )


# Documented on every route of the HTTP API, so generated clients know the error shape.
RESPONSES: dict[int | str, dict[str, object]] = {
    "4XX": {"model": ProblemDetail, "description": "Problem details (RFC 9457)"},
    422: {"model": ValidationProblemDetail, "description": "The request failed validation"},
}


def install(app: FastAPI) -> None:
    async def on_problem(_: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, Problem):
            raise exc
        return problem_response(exc.body, exc.headers)

    async def on_http_exception(_: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, StarletteHTTPException):
            raise exc
        status = HTTPStatus(exc.status_code)
        detail = exc.detail if exc.detail != status.phrase else None
        body = ProblemDetail(title=status.phrase, status=status, detail=detail)
        return problem_response(body, exc.headers)

    async def on_validation_error(_: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, RequestValidationError):
            raise exc
        status = HTTPStatus.UNPROCESSABLE_CONTENT
        body = ValidationProblemDetail(
            type="validation-error",
            title=status.phrase,
            status=status,
            errors=[
                ValidationIssue(loc=list(e["loc"]), msg=e["msg"], type=e["type"])
                for e in exc.errors()
            ],
        )
        return problem_response(body)

    async def on_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error", exc_info=exc)
        status = HTTPStatus.INTERNAL_SERVER_ERROR
        return problem_response(ProblemDetail(title=status.phrase, status=status))

    app.add_exception_handler(Problem, on_problem)
    app.add_exception_handler(StarletteHTTPException, on_http_exception)
    app.add_exception_handler(RequestValidationError, on_validation_error)
    app.add_exception_handler(Exception, on_unexpected)

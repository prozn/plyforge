"""FastAPI dependencies shared by the route modules."""

from collections.abc import AsyncIterator
from http import HTTPStatus
from typing import Annotated

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from plyforge.auth import session_user
from plyforge.models import User
from plyforge.problems import Problem
from plyforge.services import Services


def get_services(request: Request) -> Services:
    services = request.app.state.services
    if not isinstance(services, Services):
        raise TypeError("the app was not built by create_app")
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_db(services: ServicesDep) -> AsyncIterator[AsyncSession]:
    async with services.database.session() as session:
        yield session


Db = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(
    request: Request, response: Response, db: Db, services: ServicesDep
) -> User:
    # The CSRF check trusts bearer requests, so the cookie must never sign one in.
    # API tokens aren't accepted yet, so a bearer request is unauthenticated.
    bearer = request.headers.get("authorization", "").lower().startswith("bearer ")
    user = None if bearer else await session_user(db, services, request, response)
    if user is None:
        raise Problem(HTTPStatus.UNAUTHORIZED, "unauthenticated", "Sign in to continue.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]

"""The public, scriptable API. The SPA uses only this, apart from browser flows."""

from fastapi import APIRouter
from sqlalchemy import func, select

from plyforge import models
from plyforge.api.deps import CurrentUser, Db
from plyforge.api.schemas import PagingQuery, User, UserPage
from plyforge.problems import RESPONSES

router = APIRouter(prefix="/api/v1", responses=RESPONSES)


@router.get("/me", tags=["users"])
async def get_me(user: CurrentUser) -> User:
    """The signed-in member."""
    return User.model_validate(user)


@router.get("/users", tags=["users"])
async def list_users(_: CurrentUser, db: Db, paging: PagingQuery) -> UserPage:
    total = await db.scalar(select(func.count()).select_from(models.User)) or 0
    users = await db.scalars(
        select(models.User)
        .order_by(func.lower(models.User.username))
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return UserPage(
        items=[User.model_validate(u) for u in users],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )

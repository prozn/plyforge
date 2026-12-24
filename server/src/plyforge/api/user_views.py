"""The Leaderboard and user pages as the API shows them: each member's contribution,
built from their workers' Batches, and what they made."""

from datetime import datetime
from http import HTTPStatus

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from plyforge import models
from plyforge.accounts import named
from plyforge.api.contribution import contribution_by, cpu_hours, games_per_day, positions_generated
from plyforge.api.schemas import (
    LeaderboardFilters,
    LeaderboardPage,
    LeaderboardRow,
    OwnedEngine,
    TokenContribution,
    UserProfile,
)
from plyforge.api.worker_views import member_workers
from plyforge.problems import Problem
from plyforge.workers import inactive_since

# The days a user page charts games for: the Leaderboard's window.
PROFILE_DAYS = 30


def _count_by(key: InstrumentedAttribute[int], *conditions: ColumnElement[bool]) -> Select:
    return select(key.label("key"), func.count().label("count")).where(*conditions).group_by(key)


async def _rows(
    db: AsyncSession, now: datetime, *conditions: ColumnElement[bool], limit: int, offset: int
) -> list[LeaderboardRow]:
    """Members matching `conditions` with their contribution, in Leaderboard order."""
    games = contribution_by(models.WorkerToken.user_id, now).subquery()
    active = _count_by(
        models.WorkerToken.user_id,
        models.Worker.token_id == models.WorkerToken.id,
        models.Worker.last_seen_at > await inactive_since(db, now),
    ).subquery()
    tests = _count_by(models.Test.author_id).subquery()
    engines = _count_by(models.EngineOwner.user_id).subquery()
    # Members with no reported Batches, tests or Engines have no row in those subqueries.
    total = func.coalesce(games.c.games, 0)
    games_30d = func.coalesce(games.c.games_30d, 0)
    rows = await db.execute(
        select(
            models.User,
            func.coalesce(active.c.count, 0),
            total,
            func.coalesce(games.c.games_7d, 0),
            games_30d,
            games.c.cpu_seconds,
            func.coalesce(tests.c.count, 0),
            func.coalesce(engines.c.count, 0),
        )
        .outerjoin(games, games.c.key == models.User.id)
        .outerjoin(active, active.c.key == models.User.id)
        .outerjoin(tests, tests.c.key == models.User.id)
        .outerjoin(engines, engines.c.key == models.User.id)
        .where(*conditions)
        .order_by(
            games_30d.desc(),
            total.desc(),
            func.lower(models.User.username),
        )
        .limit(limit)
        .offset(offset)
    )
    return [
        LeaderboardRow(
            username=user.username,
            role=user.role,
            status=user.status,
            active_workers=active_workers,
            games=int(all_time),
            games_7d=int(last_7d),
            games_30d=int(last_30d),
            cpu_hours=cpu_hours(cpu_seconds),
            tests=test_count,
            engines=engine_count,
            joined_at=user.created_at,
        )
        for (
            user,
            active_workers,
            all_time,
            last_7d,
            last_30d,
            cpu_seconds,
            test_count,
            engine_count,
        ) in rows
    ]


async def leaderboard(
    db: AsyncSession, filters: LeaderboardFilters, now: datetime
) -> LeaderboardPage:
    """One page of the Leaderboard."""
    shown = (
        [models.UserStatus.ACTIVE, models.UserStatus.DEACTIVATED]
        if filters.deactivated
        else [models.UserStatus.ACTIVE]
    )
    listed = models.User.status.in_(shown)
    counts = (
        await db.execute(
            select(
                func.count().filter(listed),
                func.count().filter(models.User.status == models.UserStatus.DEACTIVATED),
            ).select_from(models.User)
        )
    ).one()
    return LeaderboardPage(
        items=await _rows(db, now, listed, limit=filters.limit, offset=filters.offset),
        total=counts[0],
        limit=filters.limit,
        offset=filters.offset,
        deactivated=counts[1],
    )


async def _tokens(db: AsyncSession, user_id: int, now: datetime) -> list[TokenContribution]:
    theirs = models.WorkerToken.user_id == user_id
    totals = {
        key: (int(games), cpu_seconds)
        for key, games, _, _, cpu_seconds in await db.execute(
            contribution_by(models.WorkerToken.id, now).where(theirs)
        )
    }
    workers: dict[int, int] = dict(
        (
            await db.execute(
                _count_by(
                    models.Worker.token_id, models.Worker.token_id == models.WorkerToken.id, theirs
                )
            )
        ).all()
    )
    tokens = await db.scalars(select(models.WorkerToken).where(theirs))
    entries = []
    for token in tokens:
        # A revoked token's games still count, but one that never connected is noise.
        if token.revoked_at is not None and token.id not in workers:
            continue
        games, cpu_seconds = totals.get(token.id, (0, 0))
        entries.append(
            TokenContribution(
                id=token.id,
                label=token.label,
                workers=workers.get(token.id, 0),
                games=games,
                cpu_hours=cpu_hours(cpu_seconds),
            )
        )
    entries.sort(key=lambda t: (-t.games, t.label.lower()))
    return entries


async def profile(
    db: AsyncSession, username: str, now: datetime, *, public: bool = False
) -> UserProfile:
    """A member's user page. Accounts awaiting approval have none."""
    user = await db.scalar(
        select(models.User).where(named(username), models.User.status != models.UserStatus.PENDING)
    )
    if user is None:
        raise Problem(HTTPStatus.NOT_FOUND, "user-not-found", f"There is no account {username}.")
    (row,) = await _rows(db, now, models.User.id == user.id, limit=1, offset=0)
    engines = await db.scalars(
        select(models.Engine)
        .join(models.EngineOwner, models.EngineOwner.engine_id == models.Engine.id)
        .where(models.EngineOwner.user_id == user.id)
        .order_by(func.lower(models.Engine.name))
    )
    return UserProfile(
        **row.model_dump(),
        games_per_day=await games_per_day(
            db, now, PROFILE_DAYS, models.WorkerToken.user_id == user.id
        ),
        positions=await positions_generated(db, user.id),
        tokens=[] if public else await _tokens(db, user.id, now),
        workers=await member_workers(db, user.id, now, public=public),
        owned_engines=[
            OwnedEngine(slug=e.slug, name=e.name, archived=e.archived_at is not None)
            for e in engines
        ],
    )

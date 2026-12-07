"""The Leaderboard and user pages as the API shows them: each member's contribution,
built from their workers' Batches, and what they made."""

from datetime import datetime, timedelta
from decimal import Decimal
from http import HTTPStatus

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from plyforge import models
from plyforge.accounts import named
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

_SECONDS_PER_HOUR = 3600


def _contribution(key: InstrumentedAttribute[int], now: datetime) -> Select:
    """Games and CPU time of reported Batches, grouped by `key`: a column of the
    Batch's worker token, such as its member or its own ID."""
    games = models.Batch.wins + models.Batch.losses + models.Batch.draws
    threads = models.Batch.concurrency * func.greatest(
        models.Test.dev_threads, models.Test.base_threads
    )
    seconds = func.extract("epoch", models.Batch.reported_at - models.Batch.created_at)
    return (
        select(
            key.label("key"),
            func.sum(games).label("games"),
            func.sum(games)
            .filter(models.Batch.reported_at > now - timedelta(days=7))
            .label("games_7d"),
            func.sum(games)
            .filter(models.Batch.reported_at > now - timedelta(days=30))
            .label("games_30d"),
            func.sum(threads * seconds).label("cpu_seconds"),
        )
        .select_from(models.Batch)
        .join(models.Worker, models.Worker.id == models.Batch.worker_id)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .join(models.Test, models.Test.id == models.Batch.test_id)
        .where(models.Batch.reported_at.is_not(None))
        .group_by(key)
    )


def _count_by(key: InstrumentedAttribute[int], *conditions: ColumnElement[bool]) -> Select:
    return select(key.label("key"), func.count().label("count")).where(*conditions).group_by(key)


def _hours(seconds: Decimal | float | None) -> float:
    return float(seconds or 0) / _SECONDS_PER_HOUR


async def _rows(
    db: AsyncSession, now: datetime, *conditions: ColumnElement[bool], limit: int, offset: int
) -> list[LeaderboardRow]:
    """Members matching `conditions` with their contribution, in Leaderboard order."""
    games = _contribution(models.WorkerToken.user_id, now).subquery()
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
            cpu_hours=_hours(cpu_seconds),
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
            _contribution(models.WorkerToken.id, now).where(theirs)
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
        if token.revoked_at is not None and token.id not in workers:
            continue
        games, cpu_seconds = totals.get(token.id, (0, 0))
        entries.append(
            TokenContribution(
                label=token.label,
                revoked=token.revoked_at is not None,
                workers=workers.get(token.id, 0),
                games=games,
                cpu_hours=_hours(cpu_seconds),
            )
        )
    entries.sort(key=lambda t: (-t.games, t.label.lower()))
    return entries


async def profile(db: AsyncSession, username: str, now: datetime) -> UserProfile:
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
        tokens=await _tokens(db, user.id, now),
        workers=await member_workers(db, user.id, now),
        owned_engines=[
            OwnedEngine(slug=e.slug, name=e.name, archived=e.archived_at is not None)
            for e in engines
        ],
    )

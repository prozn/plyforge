"""The public, scriptable API. The SPA uses only this, apart from browser flows."""

from collections.abc import AsyncIterable

from fastapi import APIRouter
from fastapi.sse import EventSourceResponse
from sqlalchemy import func, select

from plyforge import models, pace
from plyforge.api.deps import CurrentUser, Db, InstanceEvents, ServicesDep
from plyforge.api.schemas import InstanceTotals, PagingQuery, TestUpdated, User, UserPage
from plyforge.problems import RESPONSES
from plyforge.workers import LEASE

GAMES_PER_PAIR = 2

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


@router.get("/instance/totals", tags=["instance"])
async def get_instance_totals(_: CurrentUser, db: Db, services: ServicesDep) -> InstanceTotals:
    """What the workers are doing now, for the dashboard's totals."""
    now = services.clock.now()
    connected = await db.scalar(
        select(func.count())
        .select_from(models.Worker)
        .where(models.Worker.last_seen_at > now - LEASE)
    )
    running = await db.scalar(
        select(func.count())
        .select_from(models.Test)
        .where(models.Test.state == models.TestState.RUNNING)
    )
    # Tests with a live lease, with every Batch, since a worker's pace spans its Batches.
    leased = select(models.Batch.test_id).where(models.Batch.lease_expires_at > now)
    tests = await db.scalars(
        select(models.Test).where(
            models.Test.id.in_(leased), models.Test.state != models.TestState.FINISHED
        )
    )
    by_id = {test.id: test for test in tests.all()}
    # Across every test at once, so a worker counts once wherever its newest Batch is.
    batches = pace.playing((b for test in by_id.values() for b in test.batches), now)
    playing = [(batch, by_id[batch.test_id]) for batch in batches]
    pairs_per_second = sum(pace.pair_rate(batch, test) for batch, test in playing)
    return InstanceTotals(
        workers_connected=connected or 0,
        workers_playing=len({batch.worker_id for batch, _ in playing}),
        threads_busy=sum(batch.concurrency for batch, _ in playing),
        games_per_minute=pairs_per_second * GAMES_PER_PAIR * 60,
        tests_running=running or 0,
    )


@router.get("/events", tags=["events"], response_class=EventSourceResponse)
async def stream_events(events: InstanceEvents) -> AsyncIterable[TestUpdated]:
    """Every test's changes as Server-Sent Events. Refetch what you show once the stream
    opens: events carry no IDs and are not replayed."""
    async for event in events:
        yield event

"""Tests: creating Fixed-games and SPRT tests and following their results."""

import secrets
from collections.abc import AsyncIterable
from http import HTTPStatus

from fastapi import APIRouter
from fastapi.sse import EventSourceResponse
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from plyforge import models, stats
from plyforge.api.deps import CurrentUser, Db, ServicesDep, TestEvents, test_not_found
from plyforge.api.engines import find_engine
from plyforge.api.schemas import (
    Estimate,
    Interval,
    PagingQuery,
    ResultsPoint,
    Revision,
    SprtEta,
    SprtSettings,
    SprtStats,
    Test,
    TestCreate,
    TestHistory,
    TestPage,
    TestResults,
    TestStats,
    TestUpdated,
)
from plyforge.mirrors import MirrorError
from plyforge.problems import RESPONSES, Problem
from plyforge.services import Services

router = APIRouter(prefix="/api/v1/tests", tags=["tests"], responses=RESPONSES)


def sprt_settings_of(sprt: stats.Sprt) -> SprtSettings:
    lower, upper = sprt.bounds
    return SprtSettings(
        elo0=sprt.elo0,
        elo1=sprt.elo1,
        model=sprt.model,
        alpha=sprt.alpha,
        beta=sprt.beta,
        lower=lower,
        upper=upper,
    )


def sprt_stats_of(
    test: models.Test, sprt: stats.Sprt, point: models.ResultsPoint
) -> SprtStats | None:
    """An SPRT's statistics, from its latest history point. Only the ETA is worked out
    here, from the stored LLR, since it depends on how many pairs the test has left."""
    if (
        point.llr is None
        or point.sprt_elo is None
        or point.sprt_elo_low is None
        or point.sprt_elo_high is None
        or point.sprt_los is None
    ):
        return None
    pentanomial = test.pentanomial
    eta = None
    if test.state != models.TestState.FINISHED:
        estimate = stats.eta(pentanomial, sprt, current_llr=point.llr)
        remaining = estimate.remaining_pairs
        if test.pairs is not None:  # it stops at its maximum, verdict or not
            remaining = min(remaining, test.pairs - sum(test.reported_pentanomial))
        eta = SprtEta(pass_probability=estimate.pass_probability, remaining_pairs=remaining)
    return SprtStats(
        llr=point.llr,
        elo=point.sprt_elo,
        elo_low=point.sprt_elo_low,
        elo_high=point.sprt_elo_high,
        los=point.sprt_los,
        eta=eta,
    )


def stats_of(test: models.Test) -> TestStats | None:
    """The results' statistics, as worked out when the latest history point was added.

    That point has the same counts as the results: points are added whenever the counts
    grow, and never after an SPRT's verdict froze them. None before the first pair.
    """
    point = test.latest_point
    if point is None:
        return None
    sprt = test.sprt
    return TestStats(
        pairs=sum(point.pentanomial),
        elo=Estimate(value=point.elo, error=point.elo_error),
        los=point.los,
        nelo=Estimate(value=point.nelo, error=point.nelo_error),
        sprt=None if sprt is None else sprt_stats_of(test, sprt, point),
    )


def view_of(test: models.Test, author: str) -> Test:
    pentanomial = test.pentanomial
    wins, losses, draws = test.game_results
    sprt = test.sprt
    return Test(
        id=test.id,
        type=test.type,
        state=test.state,
        engine=test.dev_engine.slug,
        author=author,
        dev=Revision(ref=test.dev_ref, sha=test.dev_sha),
        base=Revision(ref=test.base_ref, sha=test.base_sha),
        tc=test.tc,
        games=None if test.pairs is None else test.pairs * 2,
        sprt=None if sprt is None else sprt_settings_of(sprt),
        verdict=test.verdict,
        results=TestResults(
            games=wins + losses + draws,
            wins=wins,
            losses=losses,
            draws=draws,
            pentanomial=pentanomial,
        ),
        stats=stats_of(test),
        created_at=test.created_at,
        finished_at=test.finished_at,
    )


def point_of(point: models.ResultsPoint) -> ResultsPoint:
    sprt_elo = None
    if (
        point.sprt_elo is not None
        and point.sprt_elo_low is not None
        and point.sprt_elo_high is not None
    ):
        sprt_elo = Interval(value=point.sprt_elo, low=point.sprt_elo_low, high=point.sprt_elo_high)
    return ResultsPoint(
        at=point.at,
        pairs=sum(point.pentanomial),
        elo=Estimate(value=point.elo, error=point.elo_error),
        llr=point.llr,
        sprt_elo=sprt_elo,
    )


async def publish_test(db: AsyncSession, services: Services, test_id: int) -> None:
    """Tell the event streams the test changed. Call it once the change is committed.

    It reads the test afresh under the test's row lock, which reports also take, and
    publishes before letting go. So the test and its latest point come from one moment,
    and events go out in the order the changes were committed: an earlier request can't
    publish older totals after a later one.
    """
    rows = await db.execute(
        _tests_with_authors()
        .where(models.Test.id == test_id)
        .with_for_update(of=models.Test)
        # The session may hold Batches it loaded before another request's report.
        .execution_options(populate_existing=True)
    )
    test, author = rows.unique().one()
    latest = test.latest_point
    services.events.publish(
        test_id,
        TestUpdated(
            test=view_of(test, author),
            point=None if latest is None else point_of(latest),
        ),
    )
    await db.commit()


async def _resolve(services: ServicesDep, engine: models.Engine, ref: str) -> str:
    try:
        sha = await services.mirrors.resolve(engine.id, ref)
    except MirrorError as error:
        raise Problem(
            HTTPStatus.BAD_GATEWAY,
            "repo-unreachable",
            f"The repository of {engine.name} could not be fetched: {error}",
        ) from error
    if sha is None:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "revision-not-found",
            f"{engine.name} has no branch, tag or commit called {ref}.",
        )
    return sha


def _default_profile(engine: models.Engine) -> models.BuildProfile:
    return next(p for p in engine.build_profiles if p.is_default)


@router.post("", status_code=HTTPStatus.CREATED)
async def create_test(body: TestCreate, user: CurrentUser, db: Db, services: ServicesDep) -> Test:
    """Create a Fixed-games or SPRT test, pinning both Revisions to commits."""
    engine = await find_engine(db, body.engine)
    profile = _default_profile(engine)
    sprt = body.sprt
    test = models.Test(
        type=body.type,
        state=models.TestState.PENDING,
        author_id=user.id,
        created_at=services.clock.now(),
        dev_engine=engine,
        dev_profile=profile,
        dev_ref=body.dev_ref,
        dev_sha=await _resolve(services, engine, body.dev_ref),
        base_engine=engine,
        base_profile=profile,
        base_ref=body.base_ref,
        base_sha=await _resolve(services, engine, body.base_ref),
        tc=body.tc,
        pairs=None if body.games is None else body.games // 2,
        opening_seed=secrets.randbelow(2**31),
        elo0=None if sprt is None else sprt.elo0,
        elo1=None if sprt is None else sprt.elo1,
        elo_model=None if sprt is None else sprt.model,
        alpha=None if sprt is None else sprt.alpha,
        beta=None if sprt is None else sprt.beta,
        batches=[],
    )
    db.add(test)
    await db.commit()
    await publish_test(db, services, test.id)
    return view_of(test, user.username)


def _tests_with_authors() -> Select[models.Test, str]:
    """Tests with their authors' usernames. Batches and the latest history point join
    into the same statement, so the results and their statistics come from one snapshot
    even while reports commit (ADR 0003). Read rows with `.unique()`."""
    return (
        select(models.Test, models.User.username)
        .join(models.User, models.User.id == models.Test.author_id)
        .options(joinedload(models.Test.batches), joinedload(models.Test.latest_point))
    )


@router.get("")
async def list_tests(_: CurrentUser, db: Db, paging: PagingQuery) -> TestPage:
    total = await db.scalar(select(func.count()).select_from(models.Test)) or 0
    rows = await db.execute(
        _tests_with_authors()
        .order_by(models.Test.id.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return TestPage(
        items=[view_of(test, author) for test, author in rows.unique().all()],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("/{test_id}")
async def get_test(test_id: int, _: CurrentUser, db: Db) -> Test:
    rows = await db.execute(_tests_with_authors().where(models.Test.id == test_id))
    row = rows.unique().one_or_none()
    if row is None:
        raise test_not_found(test_id)
    test, author = row
    return view_of(test, author)


# Not paged, unlike lists: the Elo chart draws every point at once, and it is the
# only reader. Page it, or thin it out on the server, if another reader needs that.
@router.get("/{test_id}/history")
async def get_test_history(test_id: int, _: CurrentUser, db: Db) -> TestHistory:
    """The results each time finished pairs were added, for the test page's charts."""
    if await db.get(models.Test, test_id) is None:
        raise test_not_found(test_id)
    points = await db.scalars(
        select(models.ResultsPoint)
        .where(models.ResultsPoint.test_id == test_id)
        .order_by(models.ResultsPoint.id)
    )
    return TestHistory(points=[point_of(p) for p in points])


@router.get("/{test_id}/events", response_class=EventSourceResponse)
async def stream_test_events(test_id: int, events: TestEvents) -> AsyncIterable[TestUpdated]:
    """One test's changes as Server-Sent Events. Refetch the test once the stream opens:
    events carry no IDs and are not replayed."""
    async for event in events:
        yield event

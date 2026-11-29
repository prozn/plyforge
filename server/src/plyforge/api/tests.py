"""Tests: creating a Fixed-games test and following its results."""

import secrets
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import Select, func, select

from plyforge import models, stats
from plyforge.api.deps import CurrentUser, Db, ServicesDep
from plyforge.api.engines import find_engine
from plyforge.api.schemas import (
    Estimate,
    PagingQuery,
    Revision,
    Test,
    TestCreate,
    TestPage,
    TestResults,
    TestStats,
)
from plyforge.mirrors import MirrorError
from plyforge.problems import RESPONSES, Problem

router = APIRouter(prefix="/api/v1/tests", tags=["tests"], responses=RESPONSES)


def stats_of(pentanomial: list[int]) -> TestStats | None:
    pairs = sum(pentanomial)
    if pairs == 0:
        return None
    elo = stats.elo(pentanomial)
    nelo = stats.nelo(pentanomial)
    return TestStats(
        pairs=pairs,
        elo=Estimate(value=elo.elo.value, error=elo.elo.error),
        los=elo.los,
        nelo=Estimate(value=nelo.value, error=nelo.error),
    )


def view_of(test: models.Test, author: str) -> Test:
    pentanomial = [0] * 5
    wins = losses = draws = 0
    for batch in test.batches:
        pentanomial = [a + b for a, b in zip(pentanomial, batch.pentanomial, strict=True)]
        wins += batch.wins
        losses += batch.losses
        draws += batch.draws
    return Test(
        id=test.id,
        type=test.type,
        state=test.state,
        engine=test.dev_engine.slug,
        author=author,
        dev=Revision(ref=test.dev_ref, sha=test.dev_sha),
        base=Revision(ref=test.base_ref, sha=test.base_sha),
        tc=test.tc,
        games=test.pairs * 2,
        results=TestResults(
            games=wins + losses + draws,
            wins=wins,
            losses=losses,
            draws=draws,
            pentanomial=pentanomial,
        ),
        stats=stats_of(pentanomial),
        created_at=test.created_at,
        finished_at=test.finished_at,
    )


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
    """Create a Fixed-games test, pinning both Revisions to commits."""
    engine = await find_engine(db, body.engine)
    profile = _default_profile(engine)
    test = models.Test(
        type=models.TestType.FIXED_GAMES,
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
        pairs=body.games // 2,
        opening_seed=secrets.randbelow(2**31),
        batches=[],
    )
    db.add(test)
    await db.commit()
    return view_of(test, user.username)


def _tests_with_authors() -> Select[models.Test, str]:
    return select(models.Test, models.User.username).join(
        models.User, models.User.id == models.Test.author_id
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
        items=[view_of(test, author) for test, author in rows.tuples()],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("/{test_id}")
async def get_test(test_id: int, _: CurrentUser, db: Db) -> Test:
    row = (await db.execute(_tests_with_authors().where(models.Test.id == test_id))).one_or_none()
    if row is None:
        raise Problem(HTTPStatus.NOT_FOUND, "test-not-found", f"There is no test {test_id}.")
    test, author = row
    return view_of(test, author)

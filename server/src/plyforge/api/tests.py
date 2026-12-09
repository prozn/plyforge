"""Tests: creating Fixed-games, SPRT and SPSA tests and following their results."""

import math
import secrets
import uuid
from collections.abc import AsyncGenerator, AsyncIterable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import NamedTuple

import anyio
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from fastapi.sse import EventSourceResponse
from psycopg.errors import DeadlockDetected
from pydantic import JsonValue
from sqlalchemy import ColumnElement, Select, delete, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from plyforge import models, network_lifecycle, pace, spsa, stats, tuning
from plyforge.api.audit import entries_page
from plyforge.api.books import book_refs, books_by_sha256
from plyforge.api.deps import (
    CurrentAuditor,
    CurrentUser,
    Db,
    ServicesDep,
    TestEvents,
    Viewer,
    find_engine,
    test_not_found,
)
from plyforge.api.engines import (
    RepoSource,
    commit_bench,
    pin_revision,
    profile_named,
    refuse_archived,
)
from plyforge.api.schemas import (
    AuditPage,
    BuildLog,
    ClonedSide,
    DraftSide,
    EffectiveSettings,
    Estimate,
    GameEndings,
    Interval,
    MatchEffectiveSettings,
    MatchTestClone,
    MatchTestCreate,
    MatchTestDraft,
    Notice,
    PagingQuery,
    ResultsPoint,
    Revision,
    SettingLayer,
    SprtEta,
    SprtSettings,
    SprtStats,
    SpsaEffectiveSettings,
    SpsaParameterProgress,
    SpsaParameterSettings,
    SpsaProgress,
    SpsaSample,
    SpsaSettings,
    SpsaTestClone,
    SpsaTestCreate,
    SpsaTestDraft,
    Test,
    TestBook,
    TestClone,
    TestCreate,
    TestDeleted,
    TestDraft,
    TestEvent,
    TestFilters,
    TestFiltersQuery,
    TestHistory,
    TestNetwork,
    TestOverrides,
    TestPage,
    TestPgns,
    TestPreview,
    TestResults,
    TestStats,
    TestUpdate,
    TestUpdated,
    TestWorker,
    TestWorkers,
    TestWorkerStatus,
    VerdictFilter,
)
from plyforge.api.worker_views import block_of, disabled_view, publish_worker, with_disabler
from plyforge.audit import Auditor, history_of, of_test, test_creation_details
from plyforge.books import BookSnapshot
from plyforge.builds import BuildSnapshot
from plyforge.defaults import (
    DEFAULT_PRIORITY,
    SCHEDULING_SETTINGS,
    SHARED_SETTINGS,
    SIDED_SETTINGS,
    DefaultLayers,
    EngineLayer,
    PresetLayer,
    Resolution,
    Resolved,
    Source,
    SpsaParameter,
    StackEntry,
    book_issues,
    books_named,
    resolve,
    spsa_parameter,
    stored_overrides,
)
from plyforge.models import AuditAction
from plyforge.permissions import may_control, may_retry, may_set_priority
from plyforge.pgns import prune
from plyforge.problems import RESPONSES, Invalid, Problem, ValidationIssue
from plyforge.services import Services
from plyforge.workers import block_not_found, retry_blocks
from plyforge_protocol import MAX_BENCH, Capabilities, Termination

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
    if test.state not in models.CLOSED_STATES:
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


def spsa_settings_of(test: models.Test) -> SpsaSettings | None:
    state = test.spsa
    if state is None or test.pairs is None:
        return None
    return SpsaSettings(
        iterations=test.pairs,
        spsa_alpha=state.alpha,
        spsa_gamma=state.gamma,
        a_ratio=state.a_ratio,
        a_offset=state.a_offset,
        pairs_per_perturbation=state.pairs_per_perturbation,
        parameters=[
            SpsaParameterSettings(**_configured(p), c=p.c, a=p.a)
            for p in tuning.stored_parameters(state)
        ],
    )


def spsa_progress_of(test: models.Test) -> SpsaProgress | None:
    state = test.spsa
    if state is None or test.pairs is None:
        return None
    return SpsaProgress(
        iterations=state.iterations,
        samples=state.samples,
        parameters=[
            SpsaParameterProgress(name=p.name, value=p.value, c=p.c)
            for p in tuning.current_parameters(state, test.pairs)
        ],
    )


def _configured(parameter: tuning.StoredParameter) -> SpsaParameter:
    """A stored parameter as its test's author gave it."""
    return SpsaParameter(
        name=parameter.name,
        kind=parameter.kind,
        start=parameter.start,
        min=parameter.minimum,
        max=parameter.maximum,
        c_end=parameter.c_end,
        r_end=parameter.r_end,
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


# An SPRT's plug-in pair estimate swings wildly before this many pairs (ADR 0004).
SPRT_ETA_MIN_PAIRS = 100


def _remaining_pairs(test: models.Test, test_stats: TestStats | None) -> float | None:
    """The pairs the test still needs, if it can tell. Unknown unless it is running:
    a queued or paused test has no workers' pace to go by (ADR 0004)."""
    if test.state != models.TestState.RUNNING:
        return None
    if test.type != models.TestType.SPRT:  # a fixed number of pairs, or of Iterations
        return None if test.pairs is None else test.pairs - sum(test.reported_pentanomial)
    if test_stats is None or test_stats.sprt is None or test_stats.sprt.eta is None:
        return None
    if test_stats.pairs < SPRT_ETA_MIN_PAIRS:
        return None
    return test_stats.sprt.eta.remaining_pairs


# About how many LLRs a test's trend line samples from its history.
TREND_POINTS = 50


async def llr_trends(db: AsyncSession, tests: Iterable[models.Test]) -> dict[int, list[float]]:
    """Each SPRT's trend line: every k-th LLR stored with its history, k chosen to give at
    most TREND_POINTS, plus the latest. Read from the stored points, so no maths (ADR 0003)."""
    ids = [test.id for test in tests if test.type == models.TestType.SPRT]
    trends: dict[int, list[float]] = {test_id: [] for test_id in ids}
    if not ids:
        return trends
    point = models.ResultsPoint
    numbered = (
        select(
            point.test_id,
            point.llr,
            point.id,
            func.row_number().over(partition_by=point.test_id, order_by=point.id).label("n"),
            func.count().over(partition_by=point.test_id).label("total"),
        )
        .where(point.test_id.in_(ids), point.llr.is_not(None))
        .subquery()
    )
    step = (numbered.c.total + TREND_POINTS - 1) // TREND_POINTS
    rows = await db.execute(
        select(numbered.c.test_id, numbered.c.llr)
        .where(or_((numbered.c.n - 1) % step == 0, numbered.c.n == numbered.c.total))
        .order_by(numbered.c.test_id, numbered.c.id)
    )
    for test_id, llr in rows:
        trends[test_id].append(llr)
    return trends


def endings_of(test: models.Test) -> GameEndings:
    endings = test.endings
    return GameEndings.model_validate(
        {ending.value: endings.get(ending, 0) for ending in Termination}
    )


def view_of(
    test: models.Test,
    author: str,
    now: datetime,
    trends: dict[int, list[float]],
    *,
    public: bool = False,
) -> Test:
    pentanomial = test.pentanomial
    wins, losses, draws = test.game_results
    sprt = test.sprt
    test_stats = stats_of(test)
    remaining = _remaining_pairs(test, test_stats)
    pgns = TestPgns(
        games=sum(file.games for file in test.pgn_files),
        bytes=sum(file.bytes for file in test.pgn_files),
        deleted=test.pgns_deleted_at is not None,
    )
    view = Test(
        id=test.id,
        type=test.type,
        state=test.state,
        engine=test.dev_engine.slug,
        base_engine=test.base_engine.slug,
        author=author,
        dev=Revision(
            ref=test.dev_ref,
            sha=test.dev_sha,
            bench=test.dev_bench,
            bench_typed=test.dev_bench_typed,
        ),
        base=Revision(
            ref=test.base_ref,
            sha=test.base_sha,
            bench=test.base_bench,
            bench_typed=test.base_bench_typed,
        ),
        dev_profile=test.dev_profile_name,
        base_profile=test.base_profile_name,
        tc=test.tc,
        reference_nps=test.reference_nps,
        scale_method=test.scale_method,
        dev_threads=test.dev_threads,
        base_threads=test.base_threads,
        dev_hash=test.dev_hash,
        base_hash=test.base_hash,
        dev_options=test.dev_options,
        base_options=test.base_options,
        syzygy=test.syzygy,
        book=None
        if test.book is None
        else TestBook.model_validate(BookSnapshot.stored(test.book), from_attributes=True),
        dev_network=_network_view(test.dev_network),
        base_network=_network_view(test.base_network),
        save_pgns=test.save_pgns,
        pgns=pgns,
        priority=test.priority,
        throughput=test.throughput,
        games=None if test.pairs is None else test.pairs * 2,
        sprt=None if sprt is None else sprt_settings_of(sprt),
        spsa=spsa_settings_of(test),
        spsa_progress=spsa_progress_of(test),
        verdict=test.verdict,
        results=TestResults(
            games=wins + losses + draws,
            wins=wins,
            losses=losses,
            draws=draws,
            pentanomial=pentanomial,
        ),
        endings=endings_of(test),
        stats=test_stats,
        llr_trend=trends.get(test.id),
        workers=len({batch.worker_id for batch in pace.playing(test.batches, now)}),
        build_failing=test.build_failing,
        eta_seconds=None if remaining is None else pace.eta_seconds(test, remaining, now),
        sources={path: Source(source) for path, source in test.setting_sources.items()},
        overrides=TestOverrides(
            SHARED_SETTINGS.validate_python(test.overrides)
            if test.type == models.TestType.SPSA
            else SIDED_SETTINGS.validate_python(test.overrides)
        ),
        preset=test.preset,
        title=test.title,
        description=test.description,
        actions=list(models.ACTIONS[test.state]),
        created_at=test.created_at,
        finished_at=test.finished_at,
    )
    return _public_test(view, test) if public else view


def _public_test(view: Test, test: models.Test) -> Test:
    return view.public_view(
        private_dev=test.dev_engine.credential_set_at is not None,
        private_base=test.base_engine.credential_set_at is not None,
    )


def _network_view(network: models.Network | None) -> TestNetwork | None:
    return None if network is None else TestNetwork(sha256=network.sha256, name=network.name)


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


def sample_of(sample: tuning.Sample) -> SpsaSample:
    return SpsaSample(
        iteration=sample.iteration, games=sample.games, at=sample.at, values=list(sample.theta)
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
    row = rows.unique().one_or_none()
    if row is None:  # deleted since the change committed, and the streams told so
        await db.commit()
        return
    test, author = row
    latest = test.latest_point
    view = view_of(test, author, services.clock.now(), await llr_trends(db, [test]))
    event = TestUpdated(
        test=view,
        point=None if latest is None else point_of(latest),
        samples=[]
        if test.spsa is None
        else [sample_of(s) for s in await tuning.latest_samples(db, test_id)],
    )
    services.events.publish(
        test_id, event, public_event=event.model_copy(update={"test": _public_test(view, test)})
    )
    await db.commit()


async def prune_pgns(db: AsyncSession, services: Services) -> None:
    """Apply the PGN retention settings, and tell the event streams of each test whose
    PGNs they deleted."""
    for test_id in await prune(db, services):
        await publish_test(db, services, test_id)


async def _checked_bench(
    services: Services,
    engine: models.Engine,
    side: models.Side | None,
    source: RepoSource,
    sha: str,
) -> int:
    """The bench of the commit's `Bench:` line, which a configuration must have when
    its Build profile checks benches and none was typed."""
    bench = await commit_bench(services, engine, source, sha)
    commit = (
        f"The commit {sha[:12]}" if side is None else f"The {side.value.title()} commit {sha[:12]}"
    )
    if bench is None:
        raise _bench_problem(side, "bench-missing", f"{commit} has no Bench: line. Type its bench.")
    if bench > MAX_BENCH:
        raise _bench_problem(
            side,
            "bench-out-of-range",
            f"{commit} says Bench: {bench}, more than {MAX_BENCH}. Type its bench.",
        )
    return bench


def _bench_problem(side: models.Side | None, type_: str, detail: str) -> Problem:
    """A problem with a side's bench, located at the draft's Bench of that side (or
    `bench` for a single-configuration test)."""
    loc: list[str | int] = ["body", "bench"] if side is None else ["body", side.value, "bench"]
    return Problem(
        HTTPStatus.UNPROCESSABLE_CONTENT,
        type_,
        detail,
        errors=[ValidationIssue(loc=loc, msg=detail, type=type_)],
    )


def _priority_forbidden(loc: list[str | int]) -> Problem:
    """Located at the priority the request gave: an Override, or a live test's edit."""
    detail = "Only approvers may set a test's priority."
    return Problem(
        HTTPStatus.FORBIDDEN,
        "priority-forbidden",
        detail,
        errors=[ValidationIssue(loc=loc, msg=detail, type="priority-forbidden")],
    )


class _Pinned(NamedTuple):
    """One side's Revision pinned to a commit, where it came from, and the bench its
    workers must report."""

    sha: str
    source: RepoSource
    bench: int | None


@dataclass(frozen=True)
class _SideBuild:
    """One side's resolved configuration and pinned commit for creating a test."""

    engine: models.Engine
    profile: models.BuildProfile
    ref: str
    pinned: _Pinned
    bench_typed: bool
    threads: int
    hash: int
    options: str
    network: str | None


@dataclass(frozen=True)
class _Draft:
    """A draft with what it resolves against loaded, and how it resolved."""

    dev_engine: models.Engine
    base_engine: models.Engine
    resolution: Resolution


type _DraftRequest = MatchTestDraft | SpsaTestDraft | MatchTestCreate | SpsaTestCreate


async def _engine_layer(
    db: AsyncSession, services: Services, engine: models.Engine, test_type: models.TestType
) -> EngineLayer:
    row = engine.defaults_for(test_type)
    networks, default_network = await network_lifecycle.network_refs(
        db, services.networks, engine.id
    )
    return EngineLayer(
        name=engine.name,
        defaults={} if row is None else row.settings,
        profiles=engine.profile_names,
        networkless_profiles=frozenset(
            profile.name
            for profile in engine.build_profiles
            if profile.network_make_variable is None
        ),
        default_profile=profile_named(engine, None).name,
        networks=networks,
        default_network=default_network,
    )


async def _resolution(
    db: AsyncSession, services: Services, draft: _DraftRequest, *, strict: bool = True
) -> _Draft:
    """Load what `draft` resolves against and resolve it. Strictly, as previews and
    creation do, it refuses archived Engines, a Preset Dev's Engine doesn't have and
    invalid settings; otherwise a missing Preset passes the Engines' values through and
    the resolution carries its errors."""
    if draft.clone_of is not None:
        await _clone_source(db, draft.clone_of)
    if isinstance(draft, SpsaTestDraft | SpsaTestCreate):
        dev_engine = base_engine = await find_engine(db, draft.engine)
        if strict:
            refuse_archived(dev_engine)
    else:
        dev_engine = await find_engine(db, draft.dev.engine)
        base_engine = await find_engine(db, draft.base.engine)
        if strict:
            refuse_archived(dev_engine)
            refuse_archived(base_engine)
    preset = None
    if draft.preset is not None:
        preset = dev_engine.preset_named(draft.preset)
        if preset is None and strict:
            where = "" if isinstance(draft, SpsaTestDraft | SpsaTestCreate) else ", on Dev,"
            message = f"{dev_engine.name}{where} has no Preset called {draft.preset}."
            raise Invalid(
                [ValidationIssue(loc=["body", "preset"], msg=message, type="value_error")]
            )
    instance = await db.get_one(models.InstanceDefaults, draft.type)
    dev = await _engine_layer(db, services, dev_engine, draft.type)
    base = (
        dev
        if base_engine is dev_engine
        else await _engine_layer(db, services, base_engine, draft.type)
    )
    given_overrides = (
        SHARED_SETTINGS.dump_python(draft.overrides, mode="json")
        if isinstance(draft, SpsaTestDraft | SpsaTestCreate)
        else SIDED_SETTINGS.dump_python(draft.overrides, mode="json")
    )
    named = books_named(
        instance.settings,
        dev.defaults,
        base.defaults,
        {} if preset is None else preset.settings,
        given_overrides,
    )
    loaded = DefaultLayers(
        instance=instance.settings,
        dev=dev,
        base=base,
        preset=None if preset is None else PresetLayer(preset.name, preset.settings),
        books=await book_refs(db, services.books, named),
    )
    resolution = resolve(
        draft.type, draft.overrides, loaded, use_instance_scheduling=draft.clone_of is not None
    )
    if strict and resolution.errors:
        raise Invalid(resolution.errors)
    if isinstance(draft, MatchTestDraft | MatchTestCreate):
        resolution.settings["base.ref"] = _base_ref(draft, base_engine)
    return _Draft(dev_engine, base_engine, resolution)


def _base_ref(draft: MatchTestDraft | MatchTestCreate, base_engine: models.Engine) -> Resolved:
    """The Base Revision: the draft's, or its Engine's default Base ref. Unlike the
    other settings, no other layer gives one, and the Dev Revision is never a default."""
    stack = [StackEntry(Source.ENGINE, base_engine.name, base_engine.default_base_ref)]
    if draft.base.ref is not None:
        stack.append(StackEntry(Source.OVERRIDE, "Override", draft.base.ref))
    return Resolved(stack[-1].value, stack[-1].source, tuple(stack))


def _check_priority(user: models.User, resolution: Resolution) -> None:
    """Only an approver may choose a priority other than the one the defaults give."""
    resolved = resolution.settings["priority"]
    if resolved.source != Source.OVERRIDE or may_set_priority(user):
        return
    below = [entry for entry in resolved.stack if entry.source != Source.OVERRIDE]
    if not below or below[-1].value != resolved.value:
        raise _priority_forbidden(["body", "overrides", "priority"])


def _reference_nps(engine: models.Engine, profile: JsonValue) -> int | None:
    """The Reference NPS a test with `engine` and its Build profile `profile` on Dev is
    at; None for a profile it doesn't have."""
    for candidate in engine.build_profiles:
        if candidate.name == profile:
            return candidate.resolved_reference_nps(engine)
    return None


def _effective(
    draft: _DraftRequest, loaded: _Draft
) -> MatchEffectiveSettings | SpsaEffectiveSettings:
    resolution = loaded.resolution
    if isinstance(draft, SpsaTestDraft | SpsaTestCreate):
        spsa_values: dict[str, JsonValue] = {
            "ref": draft.ref,
            "reference_nps": _reference_nps(
                loaded.dev_engine, resolution.settings["profile"].value
            ),
            **{path: resolved.value for path, resolved in resolution.settings.items()},
        }
        return SpsaEffectiveSettings.model_validate(spsa_values)
    values: dict[str, JsonValue] = {
        "dev": {"ref": draft.dev.ref},
        "base": {},
        "reference_nps": _reference_nps(
            loaded.dev_engine, resolution.settings["dev.profile"].value
        ),
    }
    for path, resolved in resolution.settings.items():
        side, _, name = path.rpartition(".")
        target = values[side] if side else values
        if isinstance(target, dict):
            target[name or path] = resolved.value
    return MatchEffectiveSettings.model_validate(values)


def _spsa_schedule(settings: SpsaEffectiveSettings) -> tuple[list[spsa.Parameter], spsa.Settings]:
    """An SPSA draft's parameters and schedule settings, which it resolved."""
    return [spsa_parameter(p) for p in settings.parameters], spsa.Settings(
        iterations=settings.iterations,
        alpha=settings.spsa_alpha,
        gamma=settings.spsa_gamma,
        a_ratio=settings.a_ratio,
    )


@router.post("/preview")
async def preview_test(
    body: TestDraft, user: CurrentUser, db: Db, services: ServicesDep
) -> TestPreview:
    """Resolve a draft as creating it now would, without pinning its Revisions: each
    setting's effective value, the layer that gave it and every layer that gave one."""
    raw = body.root
    draft = await _resolution(db, services, raw)
    _check_priority(user, draft.resolution)
    settings = draft.resolution.settings
    return TestPreview(
        settings=EffectiveSettings(_effective(raw, draft)),
        sources={path: resolved.source for path, resolved in settings.items()},
        stack={
            path: [
                SettingLayer(source=e.source, label=e.label, value=e.value, applied=e.applied)
                for e in resolved.stack
            ]
            for path, resolved in settings.items()
        },
        notices=[Notice.model_validate(n, from_attributes=True) for n in draft.resolution.notices],
    )


async def _pin_sides(
    services: Services,
    user: models.User,
    raw: SpsaTestCreate | MatchTestCreate,
    draft: _Draft,
    settings: SpsaEffectiveSettings | MatchEffectiveSettings,
) -> tuple[
    _SideBuild,
    _SideBuild,
    list[tuple[models.Side, models.Engine, str | None, tuple[str, ...]]],
    int | None,
]:
    if isinstance(raw, SpsaTestCreate) and isinstance(settings, SpsaEffectiveSettings):
        profile = profile_named(draft.dev_engine, settings.profile)
        sha, source = await pin_revision(services, draft.dev_engine, raw.ref, fork_of=user)
        bench = raw.bench
        if bench is None and profile.check_bench:
            bench = await _checked_bench(services, draft.dev_engine, None, source, sha)
        cfg = _SideBuild(
            engine=draft.dev_engine,
            profile=profile,
            ref=raw.ref,
            pinned=_Pinned(sha, source, bench),
            bench_typed=raw.bench is not None,
            threads=settings.threads,
            hash=settings.hash,
            options=settings.options,
            network=settings.network,
        )
        checks = [(models.Side.DEV, draft.dev_engine, settings.network, ("settings", "network"))]
        return cfg, cfg, checks, None
    if not (isinstance(raw, MatchTestCreate) and isinstance(settings, MatchEffectiveSettings)):
        raise TypeError("draft and effective settings kinds must match")
    sides: dict[models.Side, _SideBuild] = {}
    for side, engine, side_settings, ref, typed_bench in (
        (models.Side.DEV, draft.dev_engine, settings.dev, raw.dev.ref, raw.dev.bench),
        (models.Side.BASE, draft.base_engine, settings.base, settings.base.ref, raw.base.bench),
    ):
        profile = profile_named(engine, side_settings.profile)
        fork_of = user if side == models.Side.DEV else None
        sha, source = await pin_revision(services, engine, ref, fork_of=fork_of)
        bench = typed_bench
        if bench is None and profile.check_bench:
            bench = await _checked_bench(services, engine, side, source, sha)
        sides[side] = _SideBuild(
            engine=engine,
            profile=profile,
            ref=ref,
            pinned=_Pinned(sha, source, bench),
            bench_typed=typed_bench is not None,
            threads=side_settings.threads,
            hash=side_settings.hash,
            options=side_settings.options,
            network=side_settings.network,
        )
    dev_cfg, base_cfg = sides[models.Side.DEV], sides[models.Side.BASE]
    checks = [
        (models.Side.DEV, dev_cfg.engine, dev_cfg.network, ("settings", "dev", "network")),
        (models.Side.BASE, base_cfg.engine, base_cfg.network, ("settings", "base", "network")),
    ]
    return dev_cfg, base_cfg, checks, settings.games


@router.post("", status_code=HTTPStatus.CREATED)
async def create_test(
    body: TestCreate, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Test:
    """Create a test from a draft, resolved against the defaults as they are now, pinning
    its Revision(s) to commits. The test keeps each setting's effective value and the
    layer that gave it, and the Overrides as given. Only approvers may override the
    priority the defaults give."""
    user = auditor.actor
    raw = body.root
    draft = await _resolution(db, services, raw)
    resolution = draft.resolution
    _check_priority(user, resolution)
    settings = _effective(raw, draft)
    dev_cfg, base_cfg, network_checks, games_count = await _pin_sides(
        services, user, raw, draft, settings
    )
    book = None
    if settings.book is not None:
        # Checked again after pinning the Revisions, which may take a while, so the
        # snapshot never names a Book that went in the meantime; and held until the
        # test commits, so the Book isn't deleted under it.
        refs = await book_refs(db, services.books, [settings.book], for_share=True)
        if issues := book_issues(settings.book, refs, ("settings", "book")):
            raise Invalid(issues)
        found = await books_by_sha256(db, [settings.book])
        book = BookSnapshot.of(found[settings.book]).to_stored()
    for _, engine, network, loc in network_checks:
        # As for the Book: checked again, and held until the test commits.
        if issues := await network_lifecycle.live_network_issues(
            db, services.networks, engine, network, loc
        ):
            raise Invalid(issues)
    sprt = raw.type == models.TestType.SPRT and isinstance(settings, MatchEffectiveSettings)
    test = models.Test(
        type=raw.type,
        state=models.TestState.PENDING,
        author_id=user.id,
        created_at=services.clock.now(),
        dev_engine=dev_cfg.engine,
        dev_profile=dev_cfg.profile,
        dev_profile_name=dev_cfg.profile.name,
        dev_ref=dev_cfg.ref,
        dev_sha=dev_cfg.pinned.sha,
        dev_repo_url=dev_cfg.pinned.source.url,
        dev_build=BuildSnapshot.of(dev_cfg.profile).to_stored(),
        dev_bench=dev_cfg.pinned.bench,
        dev_bench_typed=dev_cfg.bench_typed,
        base_engine=base_cfg.engine,
        base_profile=base_cfg.profile,
        base_profile_name=base_cfg.profile.name,
        base_ref=base_cfg.ref,
        base_sha=base_cfg.pinned.sha,
        base_repo_url=base_cfg.pinned.source.url,
        base_build=BuildSnapshot.of(base_cfg.profile).to_stored(),
        base_bench=base_cfg.pinned.bench,
        base_bench_typed=base_cfg.bench_typed,
        dev_threads=dev_cfg.threads,
        base_threads=base_cfg.threads,
        dev_hash=dev_cfg.hash,
        base_hash=base_cfg.hash,
        dev_options=dev_cfg.options,
        base_options=base_cfg.options,
        syzygy=settings.syzygy,
        book=book,
        dev_network_sha256=dev_cfg.network,
        base_network_sha256=base_cfg.network,
        save_pgns=settings.save_pgns,
        priority=settings.priority,
        throughput=settings.throughput,
        tc=settings.tc,
        pairs=None if games_count is None else games_count // 2,
        opening_seed=secrets.randbelow(2**31),
        reference_nps=settings.reference_nps,
        scale_method=settings.scale_method,
        elo0=settings.elo0 if sprt and isinstance(settings, MatchEffectiveSettings) else None,
        elo1=settings.elo1 if sprt and isinstance(settings, MatchEffectiveSettings) else None,
        elo_model=settings.elo_model
        if sprt and isinstance(settings, MatchEffectiveSettings)
        else None,
        alpha=settings.alpha if sprt and isinstance(settings, MatchEffectiveSettings) else None,
        beta=settings.beta if sprt and isinstance(settings, MatchEffectiveSettings) else None,
        setting_sources={
            path: resolved.source.value for path, resolved in resolution.settings.items()
        },
        overrides=stored_overrides(raw.type, raw.overrides, resolution),
        preset=raw.preset,
        title=raw.title,
        description=raw.description,
        batches=[],
    )
    if isinstance(settings, SpsaEffectiveSettings):
        parameters, schedule = _spsa_schedule(settings)
        tuning.start_spsa(test, parameters, schedule, settings.pairs_per_perturbation)
    db.add(test)
    await db.flush()
    # A priority other than the default is an approver's call, so the log shows it.
    details: dict[str, JsonValue] = {"priority": test.priority, "throughput": test.throughput}
    if test.title:
        details["title"] = test.title
    auditor.test_change(
        AuditAction.TEST_CREATED,
        test,
        details=details,
        always_log=test.priority != DEFAULT_PRIORITY,
    )
    await services.webhooks.emit(db, models.WebhookEventType.TEST_CREATED, test=test)
    await db.commit()
    await publish_test(db, services, test.id)
    return view_of(test, user.username, services.clock.now(), await llr_trends(db, [test]))


async def _settings_by_path(db: AsyncSession, test: models.Test) -> dict[str, JsonValue]:
    """The creation values used for clone comparisons. For edited priority or
    throughput, read the original from the creation audit entry. Omit a setting
    from the comparison if its original value is unavailable."""
    values: dict[str, JsonValue] = {
        "tc": test.tc,
        "games": None if test.pairs is None else test.pairs * 2,
        "elo0": test.elo0,
        "elo1": test.elo1,
        "elo_model": None if test.elo_model is None else test.elo_model.value,
        "alpha": test.alpha,
        "beta": test.beta,
        "scale_method": test.scale_method.value,
        "syzygy": test.syzygy,
        "priority": test.priority,
        "throughput": test.throughput,
    }
    if (spsa_settings := spsa_settings_of(test)) is not None:
        # The settings as created: each parameter as its author gave it, without the
        # constants derived for it.
        values.update(
            spsa_settings.model_dump(
                mode="json", exclude={"a_offset": True, "parameters": {"__all__": {"c", "a"}}}
            )
        )
    settings = {path: value for path, value in values.items() if path in test.setting_sources}
    # Every test created before Books played from the start position.
    settings["book"] = None if test.book is None else BookSnapshot.stored(test.book).sha256
    # And every test created before Save PGNs saved none.
    settings["save_pgns"] = test.save_pgns
    edited = [
        path
        for path in SCHEDULING_SETTINGS
        if test.setting_sources.get(path) == Source.EDITED.value
    ]
    if edited:
        created = await test_creation_details(db, test.id)
        for path in edited:
            if path in created:
                settings[path] = created[path]
            else:
                # An edited live value cannot stand in for a missing creation value.
                del settings[path]
    if test.type == models.TestType.SPSA:
        settings.update(
            {
                "profile": test.dev_profile_name,
                # Every test created before Networks played without one.
                "network": test.dev_network_sha256,
                "threads": test.dev_threads,
                "hash": test.dev_hash,
                "options": test.dev_options,
            }
        )
    else:
        settings.update(
            {
                "dev.profile": test.dev_profile_name,
                # Every test created before Networks played without one.
                "dev.network": test.dev_network_sha256,
                "dev.threads": test.dev_threads,
                "dev.hash": test.dev_hash,
                "base.profile": test.base_profile_name,
                "base.network": test.base_network_sha256,
                "base.threads": test.base_threads,
                "base.hash": test.base_hash,
                "dev.options": test.dev_options,
                "base.options": test.base_options,
            }
        )
        if "base.ref" in test.setting_sources:
            settings["base.ref"] = test.base_ref
    return {**settings, "reference_nps": test.reference_nps}


async def _kept_bench(
    services: Services,
    test: models.Test,
    side: models.Side,
    ref: str,
    fork_of: models.User | None,
) -> int | None:
    """A side's typed bench, if `ref` still names the commit it was typed for."""
    dev = side == models.Side.DEV
    engine, sha = (test.dev_engine, test.dev_sha) if dev else (test.base_engine, test.base_sha)
    bench, typed = (
        (test.dev_bench, test.dev_bench_typed) if dev else (test.base_bench, test.base_bench_typed)
    )
    if bench is None or not typed:
        return None
    try:
        pinned, _ = await pin_revision(services, engine, ref, fork_of=fork_of)
    except Problem:
        return None
    return bench if pinned == sha else None


async def _clone_source(db: AsyncSession, test_id: int) -> models.Test:
    test = await db.get(models.Test, test_id)
    if test is None:
        raise test_not_found(test_id)
    if not test.setting_sources:
        raise Problem(
            HTTPStatus.CONFLICT,
            "clone-unsupported",
            f"Test #{test.id} was created before tests recorded their defaults, "
            "so it can't be cloned.",
        )
    return test


@router.get("/{test_id}/clone")
async def clone_test(test_id: int, user: CurrentUser, db: Db, services: ServicesDep) -> TestClone:
    """A test's draft to create again: its Revisions, Preset and Overrides other
    than priority and throughput, resolved against today's defaults. Flag changes
    from creation. Keep a typed Bench while its Revision names the same commit."""
    test = await _clone_source(db, test_id)
    overrides = {
        key: value for key, value in test.overrides.items() if key not in SCHEDULING_SETTINGS
    }
    if test.type == models.TestType.SPSA:
        spsa_draft = SpsaTestDraft(
            type=models.TestType.SPSA,
            engine=test.dev_engine.slug,
            ref=test.dev_ref,
            preset=test.preset,
            overrides=SHARED_SETTINGS.validate_python(overrides),
            clone_of=test_id,
        )
        resolved = await _resolution(db, services, spsa_draft, strict=False)
        current = {path: entry.value for path, entry in resolved.resolution.settings.items()}
        if "profile" in current:
            current["reference_nps"] = _reference_nps(resolved.dev_engine, current["profile"])
        original = await _settings_by_path(db, test)
        bench = await _kept_bench(services, test, models.Side.DEV, test.dev_ref, fork_of=user)
        return TestClone(
            SpsaTestClone(
                type=models.TestType.SPSA,
                engine=test.dev_engine.slug,
                ref=test.dev_ref,
                bench=bench,
                preset=test.preset,
                overrides=spsa_draft.overrides,
                title=test.title,
                description=test.description,
                original=original,
                changed=[
                    path
                    for path, value in original.items()
                    if path not in current or current[path] != value
                ],
            )
        )
    # Base's Revision carries over only if its author gave it; otherwise it comes from
    # its Engine's default Base ref as it is now.
    typed_base = test.setting_sources.get("base.ref") == Source.OVERRIDE.value
    draft = MatchTestDraft(
        type=test.type,
        dev=DraftSide(engine=test.dev_engine.slug, ref=test.dev_ref),
        base=DraftSide(engine=test.base_engine.slug, ref=test.base_ref if typed_base else None),
        preset=test.preset,
        overrides=SIDED_SETTINGS.validate_python(overrides),
        clone_of=test_id,
    )
    resolved = await _resolution(db, services, draft, strict=False)
    current = {path: entry.value for path, entry in resolved.resolution.settings.items()}
    if "dev.profile" in current:
        current["reference_nps"] = _reference_nps(resolved.dev_engine, current["dev.profile"])
    original = await _settings_by_path(db, test)
    base_ref = current["base.ref"]
    dev_bench = await _kept_bench(services, test, models.Side.DEV, test.dev_ref, fork_of=user)
    base_bench = await _kept_bench(
        services,
        test,
        models.Side.BASE,
        base_ref if isinstance(base_ref, str) else test.base_ref,
        fork_of=None,
    )
    return TestClone(
        MatchTestClone(
            type=test.type,
            dev=ClonedSide(engine=test.dev_engine.slug, ref=test.dev_ref, bench=dev_bench),
            base=ClonedSide(engine=test.base_engine.slug, ref=draft.base.ref, bench=base_bench),
            preset=test.preset,
            overrides=draft.overrides,
            title=test.title,
            description=test.description,
            original=original,
            changed=[
                path
                for path, value in original.items()
                if path not in current or current[path] != value
            ],
        )
    )


def _tests_with_authors() -> Select[models.Test, str]:
    """Tests with their authors' usernames. Batches and the latest history point join
    into the same statement, so the results and their statistics come from one snapshot
    even while reports commit (ADR 0003). Read rows with `.unique()`."""
    return (
        select(models.Test, models.User.username)
        .join(models.User, models.User.id == models.Test.author_id)
        .options(joinedload(models.Test.batches), joinedload(models.Test.latest_point))
    )


def _matching(filters: TestFilters) -> list[ColumnElement[bool]]:
    """The conditions a test must meet to pass `filters`."""
    conditions: list[ColumnElement[bool]] = []
    if filters.state:
        conditions.append(models.Test.state.in_(filters.state))
    if filters.engine is not None:
        # By its slug now, or one it was renamed from.
        engine_ids = (
            select(models.Engine.id)
            .where(models.Engine.slug == filters.engine)
            .union(
                select(models.EngineSlug.engine_id).where(models.EngineSlug.slug == filters.engine)
            )
        )
        conditions.append(models.Test.dev_engine_id.in_(engine_ids))
    if filters.author is not None:
        author_ids = select(models.User.id).where(
            func.lower(models.User.username) == filters.author.lower()
        )
        conditions.append(models.Test.author_id.in_(author_ids))
    if filters.verdict is not None:
        verdict = {
            VerdictFilter.PASSED: models.Verdict.PASSED,
            VerdictFilter.FAILED: models.Verdict.FAILED,
            VerdictFilter.NONE: None,
        }[filters.verdict]
        conditions.append(models.Test.state.in_(models.CLOSED_STATES))
        conditions.append(
            models.Test.verdict.is_(None) if verdict is None else models.Test.verdict == verdict
        )
    return conditions


@router.get("")
async def list_tests(
    viewer: Viewer, db: Db, services: ServicesDep, filters: TestFiltersQuery
) -> TestPage:
    now = services.clock.now()
    matching = _matching(filters)
    total = await db.scalar(select(func.count()).select_from(models.Test).where(*matching)) or 0
    rows = await db.execute(
        _tests_with_authors()
        .where(*matching)
        .order_by(models.Test.id.desc())
        .limit(filters.limit)
        .offset(filters.offset)
    )
    found = rows.unique().all()
    trends = await llr_trends(db, [test for test, _ in found])
    return TestPage(
        items=[view_of(test, author, now, trends, public=viewer is None) for test, author in found],
        total=total,
        limit=filters.limit,
        offset=filters.offset,
    )


async def find_test_view(
    db: AsyncSession, test_id: int, now: datetime, *, public: bool = False
) -> Test | None:
    """The test as the API shows it at `now`, if it exists."""
    rows = await db.execute(_tests_with_authors().where(models.Test.id == test_id))
    row = rows.unique().one_or_none()
    if row is None:
        return None
    test, author = row
    return view_of(test, author, now, await llr_trends(db, [test]), public=public)


async def _test_view(
    db: AsyncSession, services: Services, test_id: int, *, public: bool = False
) -> Test:
    view = await find_test_view(db, test_id, services.clock.now(), public=public)
    if view is None:
        raise test_not_found(test_id)
    return view


@router.get("/{test_id}")
async def get_test(test_id: int, viewer: Viewer, db: Db, services: ServicesDep) -> Test:
    return await _test_view(db, services, test_id, public=viewer is None)


@router.get(
    "/{test_id}/pgn.gz",
    response_class=StreamingResponse,
    responses={HTTPStatus.OK: {"content": {"application/gzip": {}}}},
)
async def download_test_pgns(
    test_id: int, _: CurrentUser, db: Db, services: ServicesDep
) -> StreamingResponse:
    """The games its workers uploaded so far, as one gzip PGN file in Batch order. It
    works while the test runs."""
    test = await _find_test(db, test_id)
    if test.pgns_deleted_at is not None:
        raise Problem(HTTPStatus.GONE, "pgns-deleted", "The test's PGNs were deleted.")
    paths = [services.pgns.path(test.id, row.batch_id) for row in test.pgn_files]
    if not paths:
        raise Problem(HTTPStatus.NOT_FOUND, "no-pgns", "The test has no PGNs yet.")
    await db.commit()
    # Gone since they were listed, as when retention or a delete got there first.
    if (chunks := await services.pgns.concatenated(paths)) is None:
        raise Problem(HTTPStatus.GONE, "pgns-deleted", "The test's PGNs were deleted.")
    return StreamingResponse(
        chunks,
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="plyforge-test-{test.id}.pgn.gz"'},
    )


# Not paged, unlike lists: the Elo chart draws every point at once, and it is the
# only reader. Page it, or thin it out on the server, if another reader needs that.
@router.get("/{test_id}/history")
async def get_test_history(test_id: int, _: Viewer, db: Db) -> TestHistory:
    """The results each time finished pairs were added, for the test page's charts."""
    if await db.get(models.Test, test_id) is None:
        raise test_not_found(test_id)
    points = await db.scalars(
        select(models.ResultsPoint)
        .where(models.ResultsPoint.test_id == test_id)
        .order_by(models.ResultsPoint.id)
    )
    return TestHistory(
        points=[point_of(p) for p in points],
        samples=[sample_of(s) for s in await tuning.samples(db, test_id)],
    )


@router.get("/{test_id}/audit")
async def list_test_audit_entries(
    test_id: int, _: CurrentUser, db: Db, paging: PagingQuery
) -> AuditPage:
    """The test's History, newest first: its creation, who paused, resumed, edited or
    ended it, the workers Blocked from it and let back, and its verdict."""
    if await db.get(models.Test, test_id) is None:
        raise test_not_found(test_id)
    return await entries_page(db, history_of(test_id), paging)


@router.get("/{test_id}/events", response_class=EventSourceResponse)
async def stream_test_events(test_id: int, events: TestEvents) -> AsyncIterable[TestEvent]:
    """One test's changes as Server-Sent Events. Refetch the test once the stream opens:
    events carry no IDs and are not replayed."""
    async for event in events:
        # A test's stream is never sent instance-wide events.
        if isinstance(event, TestUpdated | TestDeleted):
            yield event


async def _locked_test(db: AsyncSession, test_id: int) -> models.Test:
    """The test, under the row lock that reports and offers take."""
    test = await db.scalar(
        select(models.Test)
        .where(models.Test.id == test_id)
        .with_for_update(of=models.Test)
        .execution_options(populate_existing=True)
    )
    if test is None:
        raise test_not_found(test_id)
    return test


def _state_word(state: models.TestState) -> str:
    """The state as people read it: a pending test is Queued (GLOSSARY)."""
    return "queued" if state == models.TestState.PENDING else state.value


def _state_conflict(test: models.Test, allowed: frozenset[models.TestState]) -> Problem:
    needed = " or ".join(_state_word(state) for state in models.TestState if state in allowed)
    return Problem(
        HTTPStatus.CONFLICT,
        "test-state-conflict",
        f"Test {test.id} is {_state_word(test.state)}; only a {needed} test allows that.",
    )


def _check_control(user: models.User, test: models.Test) -> None:
    if not may_control(user, test):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "test-forbidden",
            f"Only the test's author or an approver may control test {test.id}.",
        )


# The entry each action leaves in the test's History. Deleting records its own.
_AUDITED = {
    models.TestAction.PAUSE: AuditAction.TEST_PAUSED,
    models.TestAction.RESUME: AuditAction.TEST_RESUMED,
    models.TestAction.FINISH: AuditAction.TEST_FINISHED,
    models.TestAction.CANCEL: AuditAction.TEST_CANCELLED,
}
# The webhook event each action sends. Someone finishing or cancelling a test stops it;
# `test.finished` is for a test that ends by itself.
_WEBHOOK_EVENTS = {
    models.TestAction.PAUSE: models.WebhookEventType.TEST_PAUSED,
    models.TestAction.RESUME: models.WebhookEventType.TEST_RESUMED,
    models.TestAction.FINISH: models.WebhookEventType.TEST_STOPPED,
    models.TestAction.CANCEL: models.WebhookEventType.TEST_STOPPED,
}


def _audit_edit(auditor: Auditor, test: models.Test, priority: int, throughput: int) -> None:
    """Record what an edit changed, if anything: each setting's old and new value. A
    priority change is the approvers', so the log shows it whoever's test it is."""
    details: dict[str, JsonValue] = {}
    if test.priority != priority:
        details["priority"] = {"from": priority, "to": test.priority}
    if test.throughput != throughput:
        details["throughput"] = {"from": throughput, "to": test.throughput}
    if details:
        auditor.test_change(
            AuditAction.TEST_EDITED, test, details=details, always_log="priority" in details
        )


@asynccontextmanager
async def _controlled(
    db: AsyncSession,
    services: Services,
    auditor: Auditor,
    test_id: int,
    action: models.TestAction,
) -> AsyncGenerator[models.Test]:
    """The test, locked, for `action` to change, if the user may control it and its
    state allows the action. Once the block ends the change is recorded in the test's
    History and committed, and the event streams told; workers learn of it at their
    next report."""
    test = await _locked_test(db, test_id)
    _check_control(auditor.actor, test)
    allowed = models.states_allowing(action)
    if test.state not in allowed:
        raise _state_conflict(test, allowed)
    priority, throughput = test.priority, test.throughput
    yield test
    if action == models.TestAction.EDIT:
        _audit_edit(auditor, test, priority, throughput)
    else:
        auditor.test_change(_AUDITED[action], test)
        await services.webhooks.emit(
            db,
            _WEBHOOK_EVENTS[action],
            test=test,
            details={"by": auditor.actor.username, "action": action.value},
        )
    await db.commit()
    await publish_test(db, services, test_id)


def _end(test: models.Test, state: models.TestState, now: datetime) -> None:
    test.state = state
    test.finished_at = now


@router.post("/{test_id}/pause")
async def pause_test(test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor) -> Test:
    """Pause a pending or running test. Its workers stop at their next report, keeping
    the pairs they reported; the rest go back to the test."""
    async with _controlled(db, services, auditor, test_id, models.TestAction.PAUSE) as test:
        test.state = models.TestState.PAUSED
    return await _test_view(db, services, test_id)


@router.post("/{test_id}/resume")
async def resume_test(test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor) -> Test:
    """Put a paused test back in the queue, so workers are offered it again. It is
    pending until a worker takes a Batch of it, as a new test is."""
    async with _controlled(db, services, auditor, test_id, models.TestAction.RESUME) as test:
        test.state = models.TestState.PENDING
    return await _test_view(db, services, test_id)


@router.post("/{test_id}/finish")
async def finish_test(test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor) -> Test:
    """Finish a test now, without a verdict. Its workers stop at their next report.
    Unlike a verdict this freezes nothing: reports already in flight still count."""
    async with _controlled(db, services, auditor, test_id, models.TestAction.FINISH) as test:
        _end(test, models.TestState.FINISHED, services.clock.now())
    return await _test_view(db, services, test_id)


@router.post("/{test_id}/cancel")
async def cancel_test(test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor) -> Test:
    """Cancel a test: it ends without a verdict, as when finished, but is marked as
    stopped short. Reports already in flight still count."""
    async with _controlled(db, services, auditor, test_id, models.TestAction.CANCEL) as test:
        _end(test, models.TestState.CANCELLED, services.clock.now())
    return await _test_view(db, services, test_id)


@router.patch("/{test_id}")
async def update_test(
    test_id: int, body: TestUpdate, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Test:
    """Change a pending, running or paused test's priority or throughput. Running
    Batches carry on; the change applies from the test's next Batch. Only approvers
    may change the priority."""
    async with _controlled(db, services, auditor, test_id, models.TestAction.EDIT) as test:
        if body.priority is not None and not may_set_priority(auditor.actor):
            raise _priority_forbidden(["body", "priority"])
        edited: dict[str, str] = {}
        if body.priority is not None and body.priority != test.priority:
            test.priority = body.priority
            edited["priority"] = Source.EDITED.value
        if body.throughput is not None and body.throughput != test.throughput:
            test.throughput = body.throughput
            edited["throughput"] = Source.EDITED.value
        # Its sources say where each value came from, so a changed one is now the
        # editor's; the Overrides stay as the author gave them. Tests from before the
        # defaults stack have no sources to mark.
        if edited and test.setting_sources:
            test.setting_sources = {**test.setting_sources, **edited}
    return await _test_view(db, services, test_id)


@router.delete("/{test_id}", status_code=HTTPStatus.NO_CONTENT)
async def delete_test(test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor) -> None:
    """Delete a test in any state, with its Batches, results, Blocks and History. Its
    workers drop their Batches at their next report. The audit log keeps a snapshot of
    it."""
    for attempt in range(_DELETE_ATTEMPTS):
        try:
            await _delete(db, services, auditor, test_id)
            break
        except DBAPIError as error:
            await db.rollback()
            if attempt + 1 == _DELETE_ATTEMPTS or not isinstance(error.orig, DeadlockDetected):
                raise
    event = TestDeleted(test_id=test_id)
    services.events.publish(test_id, event, public_event=event)


# A Batch handed out between locking the test's Batches and the test itself can still
# meet a worker's call in the other order; Postgres aborts one side, and this retries.
_DELETE_ATTEMPTS = 2


# What the audit log keeps of a deleted test, whose page is gone with it.
_DELETED_SNAPSHOT = {
    "id",
    "type",
    "engine",
    "author",
    "dev",
    "base",
    "tc",
    "state",
    "verdict",
    "results",
    "stats",
    "created_at",
    "finished_at",
}


async def _delete(db: AsyncSession, services: Services, auditor: Auditor, test_id: int) -> None:
    # Worker calls lock a Batch, then its test, so take the locks in that order.
    await db.execute(
        select(models.Batch.id)
        .where(models.Batch.test_id == test_id)
        .order_by(models.Batch.id)
        .with_for_update()
    )
    test = await _locked_test(db, test_id)
    _check_control(auditor.actor, test)
    snapshot = (await _test_view(db, services, test_id)).model_dump(
        mode="json", include=_DELETED_SNAPSHOT
    )
    # Every deletion is logged, the author's own too: nothing else is left to show.
    auditor.record(AuditAction.TEST_DELETED, of_test(test), details=snapshot)
    # Deleted by the database's cascades, which the ORM would otherwise try to unlink.
    await db.execute(delete(models.Test).where(models.Test.id == test_id))
    # The entries only its History showed go with it; the log keeps its own.
    await db.execute(
        delete(models.AuditEntry).where(*history_of(test_id), ~models.AuditEntry.in_log)
    )
    await db.commit()
    await anyio.to_thread.run_sync(services.pgns.remove_test, test_id)


def _compilers_label(batch: models.Batch) -> str | None:
    """The compilers a Batch's engines were built with: one, such as `gcc 15.2.0`, when
    both sides agree or only one is known; otherwise each side's."""
    dev, base = batch.dev_compiler, batch.base_compiler
    if dev is None or base is None or dev == base:
        return dev or base
    return f"Dev {dev}, Base {base}"


async def workers_of_test(
    db: AsyncSession, test: models.Test, now: datetime, *, public: bool = False
) -> TestWorkers:
    """The workers that have had a Batch of the test or are Blocked from it."""
    blocks = {block.worker_id: block for block in test.blocks}
    ids = {batch.worker_id for batch in test.batches} | blocks.keys()
    rows = await db.execute(
        with_disabler(
            select(models.Worker, models.User.username)
            .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
            .join(models.User, models.User.id == models.WorkerToken.user_id)
            .where(models.Worker.id.in_(ids))
        )
    )
    playing = {batch.worker_id for batch in pace.playing(test.batches, now)}
    workers: list[TestWorker] = []
    for worker, owner, disabled_by in rows:
        batches = [batch for batch in test.batches if batch.worker_id == worker.id]
        benched = [batch for batch in batches if batch.nps_factor is not None]
        latest = max(benched, key=lambda b: b.id, default=None)
        built = [b for b in batches if b.dev_compiler is not None or b.base_compiler is not None]
        compiled = max(built, key=lambda b: b.id, default=None)
        reports = [batch.reported_at for batch in batches if batch.reported_at is not None]
        block = blocks.get(worker.id)
        status = TestWorkerStatus.IDLE
        if block is not None:
            status = TestWorkerStatus.BLOCKED
        elif worker.id in playing:
            status = TestWorkerStatus.PLAYING
        capabilities = Capabilities.model_validate(worker.capabilities)
        workers.append(
            TestWorker(
                id=worker.id,
                name=worker.name,
                owner=owner,
                cpu=capabilities.cpu,
                threads=capabilities.threads,
                nps_factor=latest.nps_factor if latest else None,
                compiler=None if compiled is None else _compilers_label(compiled),
                pairs=sum(pace.finished_pairs(batch) for batch in batches),
                status=status,
                block=None if block is None else block_of(block),
                disabled=disabled_view(worker, disabled_by),
                last_report_at=max(reports, default=None),
            )
        )
    if public:
        workers = [worker.public_view() for worker in workers]
    workers.sort(
        key=lambda w: (
            w.block is None,
            -w.last_report_at.timestamp() if w.last_report_at else math.inf,
            w.name,
        )
    )
    return TestWorkers(workers=workers)


async def _find_test(db: AsyncSession, test_id: int) -> models.Test:
    test = await db.get(models.Test, test_id, populate_existing=True)
    if test is None:
        raise test_not_found(test_id)
    return test


# Not paged, like the history: one table of the workers a test has had, which the
# test page shows whole. A test has at most as many rows as the instance has workers.
@router.get("/{test_id}/workers")
async def get_test_workers(
    test_id: int, viewer: Viewer, db: Db, services: ServicesDep
) -> TestWorkers:
    """The test's workers table."""
    test = await _find_test(db, test_id)
    return await workers_of_test(db, test, services.clock.now(), public=viewer is None)


@router.post("/{test_id}/workers/{worker_id}/retry")
async def retry_worker(
    test_id: int, worker_id: uuid.UUID, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> TestWorkers:
    """Clear a worker's Block on the test, so it may be given the test's Batches again.
    Open to the test's author, an Owner of its Engines and approvers. Returns the test's
    workers table."""
    test = await _find_test(db, test_id)
    if not may_retry(auditor.actor, test):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "retry-forbidden",
            "Only the test's author, an Owner of its Engine or an approver may retry it.",
        )
    block = await db.get(models.TestBlock, (test_id, worker_id))
    if block is None:
        raise block_not_found(worker_id, test_id)
    worker = await db.get_one(models.Worker, worker_id)
    await retry_blocks(db, auditor, worker, [(block, test)])
    await db.commit()
    await publish_test(db, services, test_id)
    publish_worker(services, worker_id)
    test = await _find_test(db, test_id)
    return await workers_of_test(db, test, services.clock.now())


@router.get("/{test_id}/workers/{worker_id}/build-log")
async def get_build_log(test_id: int, worker_id: uuid.UUID, _: CurrentUser, db: Db) -> BuildLog:
    """The end of the build log of a worker Blocked from the test by a failed build."""
    block = await db.get(models.TestBlock, (test_id, worker_id))
    if block is None or block.log is None or block.side is None or block.detail is None:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "build-log-not-found",
            f"Worker {worker_id} has no failed build on test {test_id}.",
        )
    worker = await db.get_one(models.Worker, worker_id)
    return BuildLog(
        worker=worker.name,
        side=block.side,
        error=block.detail,
        log=block.log,
        since=block.created_at,
    )

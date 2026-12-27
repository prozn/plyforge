"""The public, scriptable API. The SPA uses only this, apart from browser flows."""

import uuid
from collections import Counter
from collections.abc import AsyncIterable
from http import HTTPStatus

import anyio
from fastapi import APIRouter
from fastapi.sse import EventSourceResponse
from pydantic import JsonValue
from sqlalchemy import func, select

from plyforge import models, pace
from plyforge.api.books import layer_book_issues
from plyforge.api.datagen_runs import apply_training_data_limits
from plyforge.api.deps import (
    AdminAuditor,
    AdminUser,
    CurrentUser,
    Db,
    InstanceEvents,
    ServicesDep,
    SignedInUser,
    Viewer,
)
from plyforge.api.schemas import (
    DiskSpace,
    InstanceEvent,
    InstanceSettings,
    InstanceSettingsUpdate,
    InstanceStorage,
    InstanceTotals,
    PublicViewAvailability,
    SignInMethods,
    StoredFiles,
    User,
)
from plyforge.api.tests import GAMES_PER_PAIR, prune_pgns
from plyforge.audit import CREDENTIAL_SET, INSTANCE
from plyforge.defaults import INSTANCE_DEFAULTS, InstanceDefaults, instance_issues, layer_changes
from plyforge.file_store import disk_space
from plyforge.github import OAuthApp, callback_url
from plyforge.problems import RESPONSES, Invalid, Problem
from plyforge.settings import Settings
from plyforge.workers import inactive_since

router = APIRouter(prefix="/api/v1", responses=RESPONSES)


@router.get("/me", tags=["users"])
async def get_me(user: SignedInUser) -> User:
    """The signed-in account, which may be awaiting approval."""
    return User.model_validate(user)


def _instance_settings(settings: models.InstanceSettings, config: Settings) -> InstanceSettings:
    return InstanceSettings(
        public_view=settings.public_view,
        allow_search_engines=settings.allow_search_engines,
        open_registration=settings.open_registration,
        github_sign_in=settings.github_sign_in,
        github_client_id=settings.github_client_id,
        github_client_secret_set=settings.github_client_secret is not None,
        github_callback_url=callback_url(config),
        max_book_mb=settings.max_book_mb,
        max_network_mb=settings.max_network_mb,
        pgn_retention_days=settings.pgn_retention_days,
        pgn_max_mb=settings.pgn_max_mb,
        training_data_retention_days=settings.training_data_retention_days,
        training_data_max_mb=settings.training_data_max_mb,
        training_data_cap_mb=settings.training_data_cap_mb,
    )


@router.get("/me/sign-in-methods", tags=["users"])
async def get_sign_in_methods(user: SignedInUser) -> SignInMethods:
    """How the signed-in account signs in: with a password, with GitHub, or both."""
    return SignInMethods(password=user.password_hash is not None, github=user.github_login)


@router.get("/instance/public-view", tags=["instance"])
async def get_public_view(_: Viewer, db: Db) -> PublicViewAvailability:
    """Registration availability for visitors admitted to the Public view."""
    settings = await db.get_one(models.InstanceSettings, 1)
    return PublicViewAvailability(open_registration=settings.open_registration)


@router.get("/instance/settings", tags=["instance"])
async def get_instance_settings(_: AdminUser, db: Db, services: ServicesDep) -> InstanceSettings:
    """The instance-wide switches. Admins only."""
    settings = await db.get_one(models.InstanceSettings, 1)
    return _instance_settings(settings, services.settings)


def _update_access_settings(
    settings: models.InstanceSettings, body: InstanceSettingsUpdate
) -> None:
    if body.public_view is not None:
        settings.public_view = body.public_view
    if body.allow_search_engines is not None:
        settings.allow_search_engines = body.allow_search_engines
    if body.open_registration is not None:
        settings.open_registration = body.open_registration
    if body.github_client_id is not None:
        settings.github_client_id = body.github_client_id
    if body.github_client_secret is not None:
        settings.github_client_secret = body.github_client_secret
    if body.github_sign_in is not None:
        settings.github_sign_in = body.github_sign_in
    if settings.github_sign_in and OAuthApp.of(settings) is None:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "github-app-missing",
            "GitHub sign-in needs the client ID and secret of an OAuth app at GitHub.",
        )


@router.patch("/instance/settings", tags=["instance"])
async def update_instance_settings(
    body: InstanceSettingsUpdate, db: Db, services: ServicesDep, auditor: AdminAuditor
) -> InstanceSettings:
    """Change the instance-wide switches given. Admins only. The audit log records each
    change, and that the GitHub client secret was set, never its value."""
    settings = await db.get_one(models.InstanceSettings, 1, with_for_update=True)
    before = _instance_settings(settings, services.settings)
    _update_access_settings(settings, body)
    if body.max_book_mb is not None:
        settings.max_book_mb = body.max_book_mb
    if body.max_network_mb is not None:
        settings.max_network_mb = body.max_network_mb
    if "pgn_retention_days" in body.model_fields_set:
        settings.pgn_retention_days = body.pgn_retention_days
    if "pgn_max_mb" in body.model_fields_set:
        settings.pgn_max_mb = body.pgn_max_mb
    if "training_data_retention_days" in body.model_fields_set:
        settings.training_data_retention_days = body.training_data_retention_days
    if "training_data_max_mb" in body.model_fields_set:
        settings.training_data_max_mb = body.training_data_max_mb
    if body.training_data_cap_mb is not None:
        settings.training_data_cap_mb = body.training_data_cap_mb
    after = _instance_settings(settings, services.settings)
    details: dict[str, JsonValue] = {
        name: {"from": was, "to": now}
        for name, was, now in [
            ("public_view", before.public_view, after.public_view),
            ("allow_search_engines", before.allow_search_engines, after.allow_search_engines),
            ("open_registration", before.open_registration, after.open_registration),
            ("github_sign_in", before.github_sign_in, after.github_sign_in),
            ("github_client_id", before.github_client_id, after.github_client_id),
            ("max_book_mb", before.max_book_mb, after.max_book_mb),
            ("max_network_mb", before.max_network_mb, after.max_network_mb),
            ("pgn_retention_days", before.pgn_retention_days, after.pgn_retention_days),
            ("pgn_max_mb", before.pgn_max_mb, after.pgn_max_mb),
            (
                "training_data_retention_days",
                before.training_data_retention_days,
                after.training_data_retention_days,
            ),
            ("training_data_max_mb", before.training_data_max_mb, after.training_data_max_mb),
            ("training_data_cap_mb", before.training_data_cap_mb, after.training_data_cap_mb),
        ]
        if was != now
    }
    if body.github_client_secret is not None:
        details["github_client_secret"] = CREDENTIAL_SET
    if details:
        auditor.record(models.AuditAction.INSTANCE_SETTINGS_CHANGED, INSTANCE, details=details)
    await db.commit()
    if before.public_view and not after.public_view:
        services.events.end_public_streams()
    await prune_pgns(db, services)
    await apply_training_data_limits(db, services)
    return after


@router.get("/instance/defaults/{test_type}", tags=["instance"])
async def get_instance_defaults(
    test_type: models.TestType, _: CurrentUser, db: Db
) -> InstanceDefaults:
    """The instance's test defaults for a test type, at the bottom of the defaults stack."""
    row = await db.get_one(models.InstanceDefaults, test_type)
    return INSTANCE_DEFAULTS.validate_python(row.settings)


@router.put("/instance/defaults/{test_type}", tags=["instance"])
async def set_instance_defaults(
    test_type: models.TestType,
    body: InstanceDefaults,
    db: Db,
    services: ServicesDep,
    auditor: AdminAuditor,
) -> InstanceDefaults:
    """Replace the instance's test defaults for a test type. Admins only. They give every
    setting of the type and nothing else, and must make a valid test on their own. Tests
    already created keep the settings they were created with."""
    after: dict[str, JsonValue] = INSTANCE_DEFAULTS.dump_python(body, mode="json")
    issues = instance_issues(test_type, body)
    issues += await layer_book_issues(db, services.books, after, ("body",))
    if issues:
        raise Invalid(issues)
    row = await db.get_one(models.InstanceDefaults, test_type, with_for_update=True)
    before = row.settings
    row.settings = after
    if changed := layer_changes(before, row.settings):
        auditor.record(
            models.AuditAction.INSTANCE_DEFAULTS_CHANGED,
            INSTANCE,
            details={"type": test_type.value, **changed},
        )
    await db.commit()
    return body


@router.get("/instance/storage", tags=["instance"])
async def get_instance_storage(_: AdminUser, db: Db, services: ServicesDep) -> InstanceStorage:
    """How much disk the instance's Books, Networks and PGNs take, the orphaned files of
    each that no live record names, and the size and free space of the disk they are on."""
    disk = await anyio.to_thread.run_sync(disk_space, services.settings.data_dir)
    return InstanceStorage(
        books=StoredFiles.model_validate(await services.books.disk_usage(db)),
        networks=StoredFiles.model_validate(await services.networks.disk_usage(db)),
        pgns=StoredFiles.model_validate(await services.pgns.disk_usage(db)),
        disk=DiskSpace.model_validate(disk),
    )


@router.get("/instance/totals", tags=["instance"])
async def get_instance_totals(user: Viewer, db: Db, services: ServicesDep) -> InstanceTotals:
    """What the workers are doing now, for the dashboard's totals, and for admins how
    many webhooks were turned off for failing."""
    now = services.clock.now()
    connected = (
        await db.execute(
            select(
                models.Worker.id,
                models.Worker.capabilities["threads"].as_integer(),
                models.Worker.disabled_at.is_(None),
            ).where(models.Worker.last_seen_at > await inactive_since(db, now))
        )
    ).all()
    # The threads each connected worker plays on, as it reported them at its last hello,
    # unless it is disabled and so offered no work.
    offered = {worker_id: threads for worker_id, threads, enabled in connected if enabled}
    running = await db.scalar(
        select(func.count())
        .select_from(models.Test)
        .where(models.Test.state == models.TestState.RUNNING)
    )
    batches = await pace.batches_playing(db, now)
    # The tests being played that are still open.
    tests = await db.scalars(
        select(models.Test).where(
            models.Test.id.in_({batch.test_id for batch in batches}),
            models.Test.state.not_in(models.CLOSED_STATES),
        )
    )
    by_id = {test.id: test for test in tests.all()}
    playing = [(batch, by_id[batch.test_id]) for batch in batches if batch.test_id in by_id]
    pools = await pace.pools(db, [batch for batch, _ in playing])
    pairs_per_second = sum(pool.rate(by_id[test_id]) for test_id, pool in pools.items())
    busy: Counter[uuid.UUID] = Counter()
    for batch, test in playing:
        busy[batch.worker_id] += batch.concurrency * test.game_threads
    return InstanceTotals(
        workers_connected=len(connected),
        workers_playing=len(busy),
        # No more than each worker offers now: one that restarted with fewer threads
        # keeps its earlier Batch until it asks for another, and a disabled one until
        # its next report.
        threads_busy=sum(
            min(threads, offered.get(worker_id, 0)) for worker_id, threads in busy.items()
        ),
        threads_total=sum(offered.values()),
        games_per_minute=pairs_per_second * GAMES_PER_PAIR * 60,
        tests_running=running or 0,
        webhooks_auto_disabled=await db.scalar(
            select(func.count())
            .select_from(models.Webhook)
            .where(models.Webhook.auto_disabled_at.is_not(None))
        )
        if user is not None and user.role == models.Role.ADMIN
        else None,
    )


@router.get("/events", tags=["events"], response_class=EventSourceResponse)
async def stream_events(events: InstanceEvents) -> AsyncIterable[InstanceEvent]:
    """Every test's and Datagen run's changes, and workers' changes no test event shows, as
    Server-Sent Events. Refetch what you show once the stream opens: events carry no IDs and are not
    replayed."""
    async for event in events:
        yield event

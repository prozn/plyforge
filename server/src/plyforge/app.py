import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio
from fastapi import FastAPI

from plyforge import problems, spa
from plyforge.api import (
    api_tokens,
    audit,
    books,
    browser,
    engines,
    github,
    health,
    invites,
    leaderboard,
    networks,
    tests,
    users,
    v1,
    webhook_events,
    webhooks,
    worker,
    worker_tokens,
    workers,
)
from plyforge.books import BookStore
from plyforge.bootstrap import bootstrap
from plyforge.clock import Clock, SystemClock
from plyforge.csrf import CsrfMiddleware
from plyforge.db import Database, run_migrations, wait_for_database
from plyforge.draws import Draws, SystemDraws
from plyforge.github import GitHub
from plyforge.mirrors import Mirrors
from plyforge.networks import NetworkStore
from plyforge.pgns import PgnStore
from plyforge.security import Passwords
from plyforge.services import Services
from plyforge.webhooks import POLL_SECONDS, Webhooks
from plyforge.workers import announce_offline, extend_leases_after_downtime

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from fastapi.routing import APIRoute
    from httpx2 import AsyncBaseTransport
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.models import WebhookEvent
    from plyforge.settings import Settings
    from plyforge.webhooks import Rendered

logger = logging.getLogger(__name__)


def _operation_id(route: APIRoute) -> str:
    """Pin operationIds to route names so generated client names stay stable."""
    return route.name


def create_app(  # noqa: PLR0913  # all but the settings are keyword-only, with defaults
    settings: Settings,
    *,
    database: Database | None = None,
    clock: Clock | None = None,
    draws: Draws | None = None,
    passwords: Passwords | None = None,
    migrate: bool = True,
    github_transport: AsyncBaseTransport | None = None,
    webhook_transport: AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the app and bind an Instance's Services to it: `build_app` then
    `bind_instance`."""
    app = build_app(settings.web_dir)
    services = instance_services(
        settings,
        database=database,
        clock=clock,
        draws=draws,
        passwords=passwords,
        github_transport=github_transport,
        webhook_transport=webhook_transport,
    )
    bind_instance(app, services, migrate=migrate)
    return app


def instance_services(  # noqa: PLR0913  # all but the settings are keyword-only, with defaults
    settings: Settings,
    *,
    database: Database | None = None,
    clock: Clock | None = None,
    draws: Draws | None = None,
    passwords: Passwords | None = None,
    github_transport: AsyncBaseTransport | None = None,
    webhook_transport: AsyncBaseTransport | None = None,
) -> Services:
    """An Instance's Services. Nothing touches the database until the app starts.
    GitHub is reached over `github_transport` and webhooks over `webhook_transport`, the
    network by default, and SPSA tests
    draw their signs from `draws`, the operating system's randomness by default."""
    clock = clock or SystemClock()
    return Services(
        settings=settings,
        database=database or Database.connect(settings.database_url),
        clock=clock,
        draws=draws or SystemDraws(),
        mirrors=Mirrors(settings.data_dir / "mirrors", allow_file=settings.allow_file_repos),
        github=GitHub(github_transport),
        books=BookStore(settings.data_dir / "books"),
        networks=NetworkStore(settings.data_dir / "networks"),
        pgns=PgnStore(settings.data_dir / "pgns"),
        passwords=passwords or Passwords(),
        webhooks=Webhooks(clock, settings.public_url, webhook_transport),
    )


def bind_instance(app: FastAPI, services: Services, *, migrate: bool = True) -> None:
    """Serve the Instance of `services` from `app`, from its next start. An app built
    once can serve one Instance after another, but only one at a time."""
    app.state.services = services
    app.state.migrate = migrate


def _bound(app: FastAPI) -> tuple[Services, bool]:
    services, migrate = app.state.services, app.state.migrate
    if not isinstance(services, Services) or not isinstance(migrate, bool):
        raise TypeError("start the app only after bind_instance")
    return services, migrate


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None]:
    services, migrate = _bound(app)
    settings = services.settings
    if migrate:
        with anyio.fail_after(settings.database_wait_seconds):
            await wait_for_database(services.database)
        logger.info("Running database migrations")
        await anyio.to_thread.run_sync(run_migrations, settings.database_url)
    services.session_secret = await bootstrap(services.database, settings)
    async with services.database.session() as session:
        if extended := await extend_leases_after_downtime(session, services):
            logger.info("Extended %d Batch leases that ran out while Plyforge was down", extended)
    logger.info("Plyforge is ready at %s", settings.public_url)
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(_prune_pgns_regularly, services)
            tasks.start_soon(_run_webhooks, services)
            try:
                yield
            finally:
                tasks.cancel_scope.cancel()
    finally:
        services.events.close()
        await services.database.dispose()


# How often the PGN retention settings are applied, besides after each upload and each
# change to them: often enough for an age counted in days.
PGN_PRUNE_SECONDS = 3600.0


async def _prune_pgns_regularly(services: Services) -> None:
    while True:
        await anyio.sleep(PGN_PRUNE_SECONDS)
        try:
            async with services.database.session() as db:
                await tests.prune_pgns(db, services)
        except Exception:
            logger.exception("Applying the PGN retention settings failed; retrying later")


async def _run_webhooks(services: Services) -> None:
    """Deliver webhook events as they are committed, retry failed deliveries when due,
    announce workers that went offline and prune the delivery log."""

    async def render(db: AsyncSession, event: WebhookEvent) -> Rendered | None:
        return await webhook_events.render(db, services, event)

    while True:
        # Shielded, so shutting down lets the deliveries in flight finish and record
        # their attempts, rather than sending them again after the restart.
        with anyio.CancelScope(shield=True):
            try:
                async with services.database.session() as db:
                    await announce_offline(db, services)
                await services.webhooks.deliver_due(services.database, render)
                async with services.database.session() as db:
                    await services.webhooks.prune(db)
            except Exception:
                logger.exception("Delivering webhooks failed; retrying later")
        with anyio.move_on_after(POLL_SECONDS):
            await services.webhooks.woken()


def build_app(web_dir: Path | None = None) -> FastAPI:
    """The routes and middleware, serving the SPA from `web_dir` when given. Building
    them is the costly part of an app, and the same for every Instance; it serves one
    once `bind_instance` gives it Services."""
    app = FastAPI(
        title="Plyforge",
        version=_version(),
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
        generate_unique_id_function=_operation_id,
        lifespan=_lifespan,
    )
    app.add_middleware(CsrfMiddleware)
    problems.install(app)

    app.include_router(health.router)
    app.include_router(browser.router)
    app.include_router(github.router)
    app.include_router(v1.router)
    app.include_router(audit.router)
    app.include_router(users.router)
    app.include_router(leaderboard.router)
    app.include_router(invites.router)
    app.include_router(engines.router)
    app.include_router(books.router)
    app.include_router(networks.router)
    app.include_router(tests.router)
    app.include_router(worker_tokens.router)
    app.include_router(api_tokens.router)
    app.include_router(workers.router)
    app.include_router(webhooks.router)
    app.include_router(worker.router)
    app.webhooks.include_router(webhook_events.schemas)
    if web_dir is not None:
        spa.install(app, web_dir)
    return app


def _version() -> str:
    from importlib.metadata import version  # noqa: PLC0415  # read once, at app build

    return version("plyforge")

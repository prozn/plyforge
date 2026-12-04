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
    invites,
    tests,
    users,
    v1,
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
from plyforge.services import Services
from plyforge.workers import extend_leases_after_downtime

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from fastapi.routing import APIRoute
    from httpx2 import AsyncBaseTransport

    from plyforge.settings import Settings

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
    migrate: bool = True,
    github_transport: AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the app. Nothing touches the database until the app starts. GitHub is
    reached over `github_transport`, the network by default, and SPSA tests draw their
    signs from `draws`, the operating system's randomness by default."""
    services = Services(
        settings=settings,
        database=database or Database.connect(settings.database_url),
        clock=clock or SystemClock(),
        draws=draws or SystemDraws(),
        mirrors=Mirrors(settings.data_dir / "mirrors", allow_file=settings.allow_file_repos),
        github=GitHub(github_transport),
        books=BookStore(settings.data_dir / "books"),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        if migrate:
            with anyio.fail_after(settings.database_wait_seconds):
                await wait_for_database(services.database)
            logger.info("Running database migrations")
            await anyio.to_thread.run_sync(run_migrations, settings.database_url)
        services.session_secret = await bootstrap(services.database, settings)
        async with services.database.session() as session:
            if extended := await extend_leases_after_downtime(session, services):
                logger.info(
                    "Extended %d Batch leases that ran out while Plyforge was down", extended
                )
        logger.info("Plyforge is ready at %s", settings.public_url)
        try:
            yield
        finally:
            services.events.close()
            await services.database.dispose()

    app = FastAPI(
        title="Plyforge",
        version=_version(),
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
        generate_unique_id_function=_operation_id,
        lifespan=lifespan,
    )
    app.state.services = services
    app.add_middleware(CsrfMiddleware)
    problems.install(app)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        await services.database.ping()
        return {"status": "ok"}

    app.include_router(browser.router)
    app.include_router(github.router)
    app.include_router(v1.router)
    app.include_router(audit.router)
    app.include_router(users.router)
    app.include_router(invites.router)
    app.include_router(engines.router)
    app.include_router(books.router)
    app.include_router(tests.router)
    app.include_router(worker_tokens.router)
    app.include_router(api_tokens.router)
    app.include_router(workers.router)
    app.include_router(worker.router)
    if settings.web_dir is not None:
        spa.install(app, settings.web_dir)
    return app


def _version() -> str:
    from importlib.metadata import version  # noqa: PLC0415  # read once, at app build

    return version("plyforge")

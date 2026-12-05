"""Networks: an Engine's weights files, which its Owners and approvers upload.

A Network is kept exactly as it was uploaded. Uploading a file the Engine already has
returns its Network; if that Network was deleted, or its file went missing, that restores
it. Another Engine may have a Network of the same file: rows are per Engine, files per
hash.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query, Request, Response
from psycopg.errors import UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from plyforge import models
from plyforge.api.deps import ENGINES_PREFIX, CurrentAuditor, Db, PathEngine, ServicesDep
from plyforge.api.engines import check_editor_of_live_engine
from plyforge.api.schemas import Network, NetworkUpload
from plyforge.audit import of_network
from plyforge.file_store import MB, FileTooLarge, receive
from plyforge.networks import network_state, stage_network
from plyforge.problems import RESPONSES, Problem

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.networks import NetworkStore, StagedNetwork
    from plyforge.services import Services

router = APIRouter(prefix=ENGINES_PREFIX, tags=["networks"], responses=RESPONSES)


def _view(network: models.Network, store: NetworkStore) -> Network:
    return Network(
        sha256=network.sha256,
        state=network_state(store, network),
        name=network.name,
        size=network.size,
        filename=network.filename,
        added_by=network.added_by.username,
        added_at=network.added_at,
        deleted_by=None if network.deleted_by is None else network.deleted_by.username,
        deleted_at=network.deleted_at,
    )


async def _of_engine(db: AsyncSession, engine_id: int, sha256: str) -> models.Network | None:
    return await db.scalar(
        select(models.Network).where(
            models.Network.engine_id == engine_id, models.Network.sha256 == sha256
        )
    )


@router.post(
    "/{slug}/networks",
    status_code=HTTPStatus.CREATED,
    responses={HTTPStatus.OK: {"model": Network, "description": "The Network was already here."}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload_network(  # noqa: PLR0913  # the request and its dependencies
    *,
    engine: PathEngine,
    request: Request,
    upload: Annotated[NetworkUpload, Query()],
    response: Response,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> Network:
    """Add a Network to the Engine from the file sent as the request body, kept exactly
    as it came. The Engine's Owners and approvers may add one, while it isn't archived.
    A file the Engine already has comes back as its Network, with 200."""
    # The caller may add Networks to this Engine before a byte of the body is read.
    check_editor_of_live_engine(auditor.actor, engine)
    settings = await db.get_one(models.InstanceSettings, 1)
    cap = settings.max_network_mb * MB
    engine_id = engine.id
    # Release the connection while the body arrives, which may take minutes; the Network
    # is looked up and added on a fresh one afterwards.
    await db.commit()
    with services.networks.scratch() as (raw, out):
        try:
            await receive(out, request.stream(), cap, request.headers.get("content-length"))
        except FileTooLarge as error:
            raise Problem(HTTPStatus.CONTENT_TOO_LARGE, "network-too-large", str(error)) from error
        return await _add(
            raw, upload, engine_id, response=response, db=db, services=services, auditor=auditor
        )


async def _add(  # noqa: PLR0913  # the upload and the request's dependencies
    raw: Path,
    new: NetworkUpload,
    engine_id: int,
    *,
    response: Response,
    db: Db,
    services: Services,
    auditor: Auditor,
) -> Network:
    store = services.networks
    # One Network is added at a time, so the check below holds until the commit, and a
    # file published for a commit that fails can be removed without removing one that a
    # Network added at the same time relies on. Plyforge runs as one process.
    async with stage_network(store, raw) as staged, store.adding:

        async def committed() -> bool:
            return await _needed(services, staged.sha256)

        if (existing := await _of_engine(db, engine_id, staged.sha256)) is not None:
            if network_state(store, existing) is not models.NetworkState.LIVE:
                await _restore(
                    db,
                    store,
                    auditor,
                    existing,
                    staged=staged,
                    source=new.filename,
                    committed=committed,
                )
            response.status_code = HTTPStatus.OK
            return _view(existing, store)
        network = models.Network(
            engine_id=engine_id,
            sha256=staged.sha256,
            name=new.name,
            size=staged.size,
            filename=new.filename,
            added_by=auditor.actor,
            added_at=services.clock.now(),
        )
        await _insert(db, network)
        auditor.record(
            models.AuditAction.NETWORK_CREATED,
            of_network(network),
            details={
                "engine": await _slug(db, engine_id),
                "sha256": network.sha256,
                "size": network.size,
                "source": network.filename,
            },
        )
        async with store.publishing(staged, committed=committed):
            await db.commit()
        return _view(network, store)


async def _restore(  # noqa: PLR0913  # the Network, its file and what records it
    db: AsyncSession,
    store: NetworkStore,
    auditor: Auditor,
    network: models.Network,
    *,
    staged: StagedNetwork,
    source: str | None,
    committed: Callable[[], Awaitable[bool]],
) -> None:
    """Bring back a Network that someone deleted, or whose file went missing, and commit:
    the same row, as it was, so history stays whole. Hold `store.adding`."""
    before = network_state(store, network)
    network.deleted_at = None
    network.deleted_by = None
    auditor.record(
        models.AuditAction.NETWORK_RESTORED,
        of_network(network),
        details={
            "engine": await _slug(db, network.engine_id),
            "state": {"from": before.value, "to": models.NetworkState.LIVE.value},
            "source": source,
        },
    )
    async with store.publishing(staged, committed=committed):
        await db.commit()


async def _slug(db: AsyncSession, engine_id: int) -> str:
    engine = await db.get_one(models.Engine, engine_id)
    return engine.slug


async def _needed(services: Services, sha256: str) -> bool:
    """Whether a live Network of any Engine has this file after a commit that raised, as
    when Postgres committed but the reply was lost, or the file already backed another
    Engine's Network. True when that can't be told, since a file left over does less harm
    than a Network without its file."""
    try:
        async with services.database.session() as session:
            found = await session.scalar(
                select(models.Network.id)
                .where(models.Network.sha256 == sha256, models.Network.deleted_at.is_(None))
                .limit(1)
            )
            return found is not None
    except SQLAlchemyError, OSError:
        return True


async def _insert(db: AsyncSession, network: models.Network) -> None:
    db.add(network)
    try:
        await db.flush()
    except IntegrityError as error:
        if (
            isinstance(error.orig, UniqueViolation)
            and error.orig.diag.constraint_name == models.NETWORK_NAME_UNIQUE
        ):
            raise Problem(
                HTTPStatus.CONFLICT,
                "network-name-taken",
                f"The Engine already has a Network called {network.name}.",
            ) from error
        raise

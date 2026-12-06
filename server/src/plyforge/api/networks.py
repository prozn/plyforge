"""Networks: an Engine's weights files, which its Owners and approvers upload.

A Network is kept exactly as it was uploaded. Uploading a file the Engine already has
returns its Network; if that Network was deleted, or its file went missing, that restores
it. Another Engine may have a Network of the same file: rows are per Engine, files per
hash.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from plyforge import models, network_lifecycle
from plyforge.api.deps import (
    ENGINES_PREFIX,
    CurrentAuditor,
    CurrentUser,
    Db,
    PathEngine,
    ServicesDep,
)
from plyforge.api.engines import check_editor, check_editor_of_live_engine
from plyforge.api.schemas import (
    DefaultNetwork,
    DefaultNetworkChoice,
    Network,
    NetworkFiltersQuery,
    NetworkPage,
    NetworkTestUse,
    NetworkUpload,
)
from plyforge.api.uploads import received
from plyforge.audit import of_network
from plyforge.db import violates
from plyforge.file_store import MB
from plyforge.networks import network_state, stage_network
from plyforge.problems import RESPONSES, Problem

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.network_lifecycle import Usage
    from plyforge.networks import NetworkStore
    from plyforge.services import Services

router = APIRouter(prefix=ENGINES_PREFIX, tags=["networks"], responses=RESPONSES)


async def _views(
    db: AsyncSession, store: NetworkStore, engine_id: int, networks: Sequence[models.Network]
) -> list[Network]:
    """The Engine's `networks` as the API shows them, with what uses each."""
    found = await network_lifecycle.usages(db, engine_id, [n.sha256 for n in networks])
    return [_view(network, store, found[network.sha256]) for network in networks]


async def _network_view(db: AsyncSession, store: NetworkStore, network: models.Network) -> Network:
    [view] = await _views(db, store, network.engine_id, [network])
    return view


def _view(network: models.Network, store: NetworkStore, usage: Usage) -> Network:
    return Network(
        sha256=network.sha256,
        state=network_state(store, network),
        name=network.name,
        is_default=network.is_default,
        size=network.size,
        filename=network.filename,
        added_by=network.added_by.username,
        added_at=network.added_at,
        deleted_by=None if network.deleted_by is None else network.deleted_by.username,
        deleted_at=network.deleted_at,
        in_use_by=[
            NetworkTestUse(id=t.id, title=t.title, state=t.state, sides=list(t.sides))
            for t in usage.tests
        ],
        presets=usage.presets,
    )


@router.get("/{slug}/networks")
async def list_networks(
    engine: PathEngine,
    _: CurrentUser,
    db: Db,
    services: ServicesDep,
    filters: NetworkFiltersQuery,
) -> NetworkPage:
    """The Engine's Networks by name. `deleted=false` leaves out the deleted ones, which
    tests may not choose; `deleted=true` lists only those."""
    conditions = [models.Network.engine_id == engine.id]
    if filters.deleted is not None:
        deleted = models.Network.deleted_at.is_not(None)
        conditions.append(deleted if filters.deleted else ~deleted)
    total = await db.scalar(select(func.count()).select_from(models.Network).where(*conditions))
    networks = await db.scalars(
        select(models.Network)
        .where(*conditions)
        .order_by(func.lower(models.Network.name))
        .limit(filters.limit)
        .offset(filters.offset)
    )
    return NetworkPage(
        items=await _views(db, services.networks, engine.id, networks.all()),
        total=total or 0,
        limit=filters.limit,
        offset=filters.offset,
    )


@router.put("/{slug}/default-network")
async def set_default_network(
    engine: PathEngine,
    body: DefaultNetworkChoice,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> DefaultNetwork:
    """Make one of the Engine's live Networks its default, by hash, or leave it with none
    (null). Each side of a new test uses the default unless something else picks a
    Network; tests already created keep theirs. The Engine's Owners and approvers may."""
    check_editor_of_live_engine(auditor.actor, engine)
    store = services.networks
    try:
        async with store.adding:
            await network_lifecycle.lock_engine(db, engine)
            # Checked again under the lock: the Engine may have been archived, or the
            # caller lost the right to change it, while this waited.
            await db.refresh(auditor.actor)
            check_editor_of_live_engine(auditor.actor, engine)
            chosen = await network_lifecycle.set_default(db, store, auditor, engine, body.sha256)
    except network_lifecycle.NetworkNotFound as error:
        raise _not_found(engine) from error
    except network_lifecycle.NetworkNotLive as error:
        raise Problem(
            HTTPStatus.CONFLICT,
            "network-not-live",
            f"{error.network.name} is deleted or its file is missing, so it can't be the"
            " default. Upload it again first.",
        ) from error
    return DefaultNetwork(
        network=None if chosen is None else await _network_view(db, store, chosen)
    )


@router.get("/{slug}/networks/{sha256}")
async def get_network(
    engine: PathEngine, sha256: str, _: CurrentUser, db: Db, services: ServicesDep
) -> Network:
    """The Engine's Network of the file with this SHA-256, deleted or not, with what uses
    it now."""
    if (network := await network_lifecycle.network_of(db, engine.id, sha256)) is None:
        raise _not_found(engine)
    return await _network_view(db, services.networks, network)


@router.delete("/{slug}/networks/{sha256}")
async def delete_network(
    engine: PathEngine, sha256: str, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Network:
    """Delete one of the Engine's Networks: its row stays, so old tests still show what
    they used, and its file goes unless another Engine's live Network has the same file.
    Uploading the file again restores it. The Engine's Owners and approvers may, even
    while it is archived: then only its live tests keep the Network, as its default and
    Presets start none, and a default deleted stops being the default."""
    check_editor(auditor.actor, engine)
    store = services.networks
    try:
        async with store.adding:
            await network_lifecycle.lock_engine(db, engine)
            # Checked again under the lock, as for the default.
            await db.refresh(auditor.actor)
            check_editor(auditor.actor, engine)
            network = await network_lifecycle.delete(db, store, auditor, engine, sha256)
    except network_lifecycle.NetworkNotFound as error:
        raise _not_found(engine) from error
    except network_lifecycle.NetworkInUse as error:
        raise Problem(HTTPStatus.CONFLICT, "network-in-use", str(error)) from error
    return await _network_view(db, store, network)


def _not_found(engine: models.Engine) -> Problem:
    return Problem(
        HTTPStatus.NOT_FOUND, "network-not-found", f"{engine.name} has no Network with that hash."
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
    async with received(request, db, services.networks, cap, too_large="network-too-large") as raw:
        return await _add(
            raw,
            upload,
            engine,
            response=response,
            db=db,
            services=services,
            auditor=auditor,
        )


async def _add(  # noqa: PLR0913  # the upload and the request's dependencies
    raw: Path,
    new: NetworkUpload,
    engine: models.Engine,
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
        # Checked again now the body is here: the Engine may have been archived, or the
        # caller lost the right to change it, while it arrived.
        await db.refresh(engine)
        await db.refresh(auditor.actor)
        check_editor_of_live_engine(auditor.actor, engine)
        # A file already here backs another Engine's Network, so it stays whatever
        # becomes of this commit. One that wasn't stays only if the commit went through:
        # else it would bring back another Engine's missing Network unrecorded.
        was_here = store.has(staged.sha256)

        async def keep_file() -> bool:
            return was_here or await network_lifecycle.committed(
                services.database, engine.id, staged.sha256
            )

        if (
            existing := await network_lifecycle.network_of(db, engine.id, staged.sha256)
        ) is not None:
            if network_state(store, existing) is not models.NetworkState.LIVE:
                await network_lifecycle.restore(
                    db,
                    store,
                    auditor,
                    existing,
                    staged=staged,
                    source=new.filename,
                    keep_file=keep_file,
                )
            response.status_code = HTTPStatus.OK
            return await _network_view(db, store, existing)
        network = models.Network(
            engine_id=engine.id,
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
                "engine": engine.slug,
                "sha256": network.sha256,
                "size": network.size,
                "source": network.filename,
            },
        )
        async with store.publishing(staged, committed=keep_file):
            await db.commit()
        return await _network_view(db, store, network)


async def _insert(db: AsyncSession, network: models.Network) -> None:
    db.add(network)
    try:
        await db.flush()
    except IntegrityError as error:
        if violates(error, models.NETWORK_NAME_UNIQUE):
            raise Problem(
                HTTPStatus.CONFLICT,
                "network-name-taken",
                f"The Engine already has a Network called {network.name}.",
            ) from error
        raise

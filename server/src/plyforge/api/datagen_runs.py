"""Datagen runs: creating, following and controlling them, and downloading and deleting
their Training data."""

import uuid
from collections import Counter
from collections.abc import AsyncIterable, Sequence
from datetime import datetime
from http import HTTPStatus
from typing import Annotated

import anyio
from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from fastapi.sse import EventSourceResponse
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from plyforge import (
    byte_ranges,
    datagen_batches,
    models,
    network_lifecycle,
    pace,
    training_data_limits,
)
from plyforge.api.audit import entries_page
from plyforge.api.deps import (
    CurrentAuditor,
    CurrentUser,
    DatagenAuditor,
    DatagenRunEvents,
    Db,
    ServicesDep,
    Viewer,
    check_control,
    check_datagen_permission,
    check_state,
    datagen_run_not_found,
    find_engine,
    scheduling_forbidden,
)
from plyforge.api.engines import (
    checked_bench,
    given_profile,
    pin_revision,
    profile_named,
    refuse_archived,
)
from plyforge.api.paging import paged_entities
from plyforge.api.schemas import (
    AuditPage,
    DatagenBlock,
    DatagenLog,
    DatagenRun,
    DatagenRunCreate,
    DatagenRunPage,
    DatagenRunUpdate,
    DatagenRunUpdated,
    PagingQuery,
    Revision,
    TestNetwork,
)
from plyforge.audit import Auditor, history_of
from plyforge.builds import BuildSnapshot
from plyforge.defaults import DEFAULT_PRIORITY, DEFAULT_THROUGHPUT, SCHEDULING_SETTINGS
from plyforge.permissions import may_retry, may_set_scheduling
from plyforge.problems import RESPONSES, Invalid, Problem, ValidationIssue
from plyforge.services import Services
from plyforge.training_data import mark_deleted

router = APIRouter(prefix="/api/v1/datagen-runs", tags=["datagen"], responses=RESPONSES)


async def _block_owners(
    db: AsyncSession, runs: Sequence[models.DatagenRun]
) -> dict[uuid.UUID, str]:
    """The usernames of the owners of the workers Blocked from the runs, by worker."""
    blocked = {block.worker_id for run in runs for block in run.blocks}
    if not blocked:
        return {}
    rows = await db.execute(
        select(models.Worker.id, models.User.username)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .join(models.User, models.User.id == models.WorkerToken.user_id)
        .where(models.Worker.id.in_(blocked))
    )
    return {row.id: row.username for row in rows}


async def _views(
    db: AsyncSession, runs: Sequence[models.DatagenRun], now: datetime, *, public: bool = False
) -> list[DatagenRun]:
    """The runs as the API shows them, reading who is playing them and how fast."""
    owners = await _block_owners(db, runs)
    running = [run.id for run in runs if run.state == models.TestState.RUNNING]
    playing = await pace.datagen_batches_playing(db, now, run_ids=running) if running else []
    rates = await pace.datagen_thread_rates(db, running) if running else {}
    threads: Counter[int] = Counter()
    for batch in playing:
        threads[batch.run_id] += batch.lane_threads
    workers = Counter(run_id for run_id, _ in {(b.run_id, b.worker_id) for b in playing})
    views = [
        _view_of(
            run,
            owners,
            workers=workers[run.id],
            eta_seconds=pace.datagen_eta_seconds(run, rates.get(run.id), threads[run.id]),
        )
        for run in runs
    ]
    if not public:
        return views
    return [_public_run(view, run) for view, run in zip(views, runs, strict=True)]


def _public_run(view: DatagenRun, run: models.DatagenRun) -> DatagenRun:
    return view.public_view(private=run.engine.credential_set_at is not None)


async def _view(
    db: AsyncSession, services: Services, run: models.DatagenRun, *, public: bool = False
) -> DatagenRun:
    [view] = await _views(db, [run], services.clock.now(), public=public)
    return view


async def find_datagen_run_view(
    db: AsyncSession, run_id: int, now: datetime, *, public: bool = False
) -> DatagenRun | None:
    """The run as the API shows it at `now`, if it exists, with this transaction's changes."""
    await db.flush()  # what it reads afresh would otherwise undo them
    run = await db.get(models.DatagenRun, run_id, populate_existing=True)
    if run is None:
        return None
    [view] = await _views(db, [run], now, public=public)
    return view


def _view_of(
    run: models.DatagenRun,
    owners: dict[uuid.UUID, str],
    *,
    workers: int,
    eta_seconds: float | None,
) -> DatagenRun:
    network = run.network
    return DatagenRun(
        id=run.id,
        state=run.state,
        engine=run.engine.slug,
        author=run.author.username,
        revision=Revision(ref=run.ref, sha=run.sha, bench=run.bench, bench_typed=run.bench_typed),
        build_profile=run.profile_name,
        network=None if network is None else TestNetwork(sha256=network.sha256, name=network.name),
        target_positions=run.target_positions,
        games_per_chunk=run.games_per_chunk,
        extra_args=run.extra_args,
        priority=run.priority,
        throughput=run.throughput,
        chunks=run.chunks,
        games=run.games,
        positions=run.positions,
        data_bytes=run.data_bytes,
        data_deleted=run.data_deleted_at is not None,
        pause_reason=run.pause_reason,
        workers=workers,
        eta_seconds=eta_seconds,
        created_at=run.created_at,
        finished_at=run.finished_at,
        blocks=[
            DatagenBlock(
                worker_id=block.worker_id,
                worker=block.worker.name,
                owner=owners[block.worker_id],
                reason=block.reason,
                expected=block.expected,
                reported=block.reported,
                detail=block.detail,
                file=block.file,
                since=block.created_at,
            )
            for block in run.blocks
        ],
        actions=_actions(run),
    )


def _actions(run: models.DatagenRun) -> list[models.DatagenAction]:
    """What the run's state allows, but for deleting Training data it doesn't have."""
    actions = models.DATAGEN_ACTIONS[run.state]
    if run.data_bytes:
        return list(actions)
    return [a for a in actions if a != models.DatagenAction.DELETE_TRAINING_DATA]


async def _find_run(db: AsyncSession, run_id: int) -> models.DatagenRun:
    run = await db.get(models.DatagenRun, run_id)
    if run is None:
        raise datagen_run_not_found(run_id)
    return run


async def publish_datagen_run(db: AsyncSession, services: Services, run_id: int) -> None:
    """Tell the event streams the Datagen run changed. Call it once the change is
    committed. It reads the run afresh under its row lock and publishes before letting go,
    as `publish_test` does, so events go out in the order the changes were committed."""
    run = await db.get_one(models.DatagenRun, run_id, with_for_update=True, populate_existing=True)
    view = await _view(db, services, run)
    services.events.publish(
        run.work,
        DatagenRunUpdated(run=view),
        public_event=DatagenRunUpdated(run=_public_run(view, run)),
    )
    await db.commit()


async def apply_training_data_limits(db: AsyncSession, services: Services) -> None:
    """Apply the limits on Training data, and tell the event streams of each run whose data
    they deleted or that they paused."""
    for run_id in await training_data_limits.apply(db, services):
        await publish_datagen_run(db, services, run_id)


async def _commit_change(
    db: AsyncSession, services: Services, run: models.DatagenRun
) -> DatagenRun:
    """Commit what someone changed and tell the event streams. Workers learn of it at their
    next call."""
    await db.commit()
    await publish_datagen_run(db, services, run.id)
    return await _view(db, services, run)


def _refused(field: str, type_: str, message: str) -> Invalid:
    return Invalid([ValidationIssue(loc=["body", field], msg=message, type=type_)])


def _check_scheduling(user: models.User, body: DatagenRunCreate) -> None:
    """Only an approver may choose a priority or throughput other than the default, as for
    a test."""
    if may_set_scheduling(user):
        return
    if body.priority != DEFAULT_PRIORITY:
        raise scheduling_forbidden("priority", ["body", "priority"])
    if body.throughput != DEFAULT_THROUGHPUT:
        raise scheduling_forbidden("throughput", ["body", "throughput"])


async def _network(
    db: AsyncSession,
    services: Services,
    body: DatagenRunCreate,
    engine: models.Engine,
    profile: models.BuildProfile,
) -> str | None:
    """The hash of the Network the run builds with: the one given, else the Engine's
    default, unless its Build profile takes none."""
    given = "network" in body.model_fields_set
    if profile.network_make_variable is None:
        if body.network is not None:
            raise _refused(
                "network",
                "network_unused",
                f"The Build profile {profile.name} sets no network make variable, so it "
                "builds without a Network.",
            )
        return None
    if given:
        return body.network
    _, default = await network_lifecycle.network_refs(db, services.networks, engine.id)
    return default


@router.post("", status_code=HTTPStatus.CREATED)
async def create_datagen_run(
    body: DatagenRunCreate,
    db: Db,
    services: ServicesDep,
    auditor: DatagenAuditor,
) -> DatagenRun:
    """Create a Datagen run, pinning its Revision to a commit: the caller's fork's, if
    they saved one that has it, else the Engine's repo's. It keeps the Engine's command
    template and its Build profile's settings as they are now. Only members with the
    datagen permission, which approvers and admins always have. One created while Training
    data is at its cap is paused at once."""
    _check_scheduling(auditor.actor, body)
    engine = await find_engine(db, body.engine)
    refuse_archived(engine)
    if engine.datagen_command is None:
        raise _refused(
            "engine",
            "datagen_command_missing",
            f"{engine.name} has no datagen command. Set one on the Engine first.",
        )
    if body.build_profile is None:
        profile = engine.datagen_build_profile or profile_named(engine, None)
    else:
        profile = given_profile(engine, body.build_profile, "build_profile")
    sha, source = await pin_revision(services, engine, body.ref, fork_of=auditor.actor)
    bench = body.bench
    if bench is None and profile.check_bench:
        bench = await checked_bench(
            services, engine, source, sha, commit="The commit", loc=["body", "bench"]
        )
    network = await _network(db, services, body, engine, profile)
    # Held until the run commits, so the Network isn't deleted under it.
    if issues := await network_lifecycle.live_network_issues(
        db, services.networks, engine, network, ("body", "network")
    ):
        raise Invalid(issues)
    run = models.DatagenRun(
        state=models.TestState.PENDING,
        author=auditor.actor,
        created_at=services.clock.now(),
        engine=engine,
        profile_id=profile.id,
        profile_name=profile.name,
        ref=body.ref,
        sha=sha,
        repo_url=source.url,
        build=BuildSnapshot.of(profile).to_stored(),
        command=engine.datagen_command,
        extra_args=engine.datagen_extra_args if body.extra_args is None else body.extra_args,
        bench=bench,
        bench_typed=body.bench is not None,
        network_sha256=network,
        target_positions=body.target_positions,
        games_per_chunk=body.games_per_chunk,
        priority=body.priority,
        throughput=body.throughput,
    )
    capped = await training_data_limits.at_cap(db)
    db.add(run)
    await db.flush()
    auditor.datagen_run_change(
        models.AuditAction.DATAGEN_RUN_CREATED,
        run,
        details={
            "target_positions": run.target_positions,
            "priority": run.priority,
            "throughput": run.throughput,
        },
        # A priority other than the default is an approver's call, so the log shows it.
        always_log=run.priority != DEFAULT_PRIORITY,
    )
    await services.webhooks.emit(db, models.WebhookEventType.DATAGEN_RUN_CREATED, work=run)
    if capped:
        await db.flush()  # so the History has the creation before the pause
        await training_data_limits.pause(db, services, run, services.clock.now())
    return await _commit_change(db, services, run)


@router.get("")
async def list_datagen_runs(
    viewer: Viewer, db: Db, services: ServicesDep, paging: PagingQuery
) -> DatagenRunPage:
    """The Datagen runs, newest first."""
    now = services.clock.now()

    async def _to_items(runs: Sequence[models.DatagenRun]) -> list[DatagenRun]:
        return await _views(db, runs, now, public=viewer is None)

    query = select(models.DatagenRun).order_by(models.DatagenRun.id.desc())
    return await paged_entities(db, query, paging, DatagenRunPage, _to_items)


@router.get("/{run_id}")
async def get_datagen_run(run_id: int, viewer: Viewer, db: Db, services: ServicesDep) -> DatagenRun:
    return await _view(db, services, await _find_run(db, run_id), public=viewer is None)


@router.get("/{run_id}/events", response_class=EventSourceResponse)
async def stream_datagen_run_events(
    run_id: int, events: DatagenRunEvents
) -> AsyncIterable[DatagenRunUpdated]:
    """One Datagen run's changes as Server-Sent Events, one each time a Chunk is accepted
    among them. Refetch the run once the stream opens: events carry no IDs and are not
    replayed."""
    async for event in events:
        # A run's stream is never sent another's events, or instance-wide ones.
        if isinstance(event, DatagenRunUpdated):
            yield event


@router.get("/{run_id}/audit")
async def list_datagen_run_audit_entries(
    run_id: int, _: CurrentUser, db: Db, paging: PagingQuery
) -> AuditPage:
    """The run's History, newest first: its creation, who paused, resumed, edited or ended
    it, the workers Blocked from it and let back, when it reached its target, and its Training
    data being deleted."""
    run = await _find_run(db, run_id)
    return await entries_page(db, history_of(run.work), paging)


async def _locked_for(
    db: AsyncSession, auditor: Auditor, run_id: int, action: models.DatagenAction
) -> models.DatagenRun:
    """The run, under the row lock that offers and workers' calls take, for `action` to
    change, once the user is found to be allowed to and its state to take the action."""
    run = await db.get(models.DatagenRun, run_id, with_for_update=True, populate_existing=True)
    if run is None:
        raise datagen_run_not_found(run_id)
    check_control(auditor.actor, run)
    check_state(run, models.states_allowing_datagen(action))
    return run


# The state each action leaves a run in, the entry it leaves in its History and the webhook
# event it sends. Someone finishing or cancelling a run stops it; `datagen_run.finished` is
# for one that reaches its target. An edit records what it changed.
_CONTROLS = {
    models.DatagenAction.PAUSE: (
        models.TestState.PAUSED,
        models.AuditAction.DATAGEN_RUN_PAUSED,
        models.WebhookEventType.DATAGEN_RUN_PAUSED,
    ),
    models.DatagenAction.RESUME: (
        models.TestState.PENDING,
        models.AuditAction.DATAGEN_RUN_RESUMED,
        models.WebhookEventType.DATAGEN_RUN_RESUMED,
    ),
    models.DatagenAction.FINISH: (
        models.TestState.FINISHED,
        models.AuditAction.DATAGEN_RUN_FINISHED,
        models.WebhookEventType.DATAGEN_RUN_STOPPED,
    ),
    models.DatagenAction.CANCEL: (
        models.TestState.CANCELLED,
        models.AuditAction.DATAGEN_RUN_CANCELLED,
        models.WebhookEventType.DATAGEN_RUN_STOPPED,
    ),
}


async def _control(
    db: AsyncSession,
    services: Services,
    auditor: Auditor,
    run_id: int,
    action: models.DatagenAction,
) -> DatagenRun:
    """Take one of the `_CONTROLS` on the run, noting it in the run's History and telling
    webhooks."""
    resuming = action == models.DatagenAction.RESUME
    capped = resuming and await training_data_limits.at_cap(db)
    run = await _locked_for(db, auditor, run_id, action)
    if resuming:
        check_datagen_permission(auditor.actor)
    if capped:
        raise training_data_limits.cap_reached()
    state, audited, event = _CONTROLS[action]
    if state in models.CLOSED_STATES:
        await datagen_batches.end_run(db, run, state, services.clock.now())
    else:
        run.state = state
        run.pause_reason = None
    auditor.datagen_run_change(audited, run)
    await services.webhooks.emit(
        db, event, work=run, details={"by": auditor.actor.username, "action": action.value}
    )
    return await _commit_change(db, services, run)


@router.post("/{run_id}/pause")
async def pause_datagen_run(
    run_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> DatagenRun:
    """Pause a pending or running Datagen run. Its workers stop at their next report or
    Chunk, which still counts; the Chunks they don't finish go back to the run."""
    return await _control(db, services, auditor, run_id, models.DatagenAction.PAUSE)


@router.post("/{run_id}/resume")
async def resume_datagen_run(
    run_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> DatagenRun:
    """Put a paused Datagen run back in the queue, so workers are offered it again. It is
    pending until a worker takes a Batch of it, as a new run is. Needs the datagen
    permission, as creating one does, and is refused while Training data is at its cap."""
    return await _control(db, services, auditor, run_id, models.DatagenAction.RESUME)


@router.post("/{run_id}/finish")
async def finish_datagen_run(
    run_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> DatagenRun:
    """Finish a Datagen run now, short of its target. As when it reaches the target, its
    workers finish the Chunks they are playing, which still count, and begin no more."""
    return await _control(db, services, auditor, run_id, models.DatagenAction.FINISH)


@router.post("/{run_id}/cancel")
async def cancel_datagen_run(
    run_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> DatagenRun:
    """Cancel a Datagen run: it ends marked as stopped short, and its workers drop the
    Chunks they are playing. It keeps the Training data it has, and finished Chunks already
    on their way still count."""
    return await _control(db, services, auditor, run_id, models.DatagenAction.CANCEL)


@router.patch("/{run_id}")
async def update_datagen_run(
    run_id: int,
    body: DatagenRunUpdate,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> DatagenRun:
    """Change a pending, running or paused Datagen run's target, extra arguments, priority
    or throughput. Running Batches carry on; the change applies from the run's next Batch.
    A run that already has as many positions as its new target finishes. Raising
    the target needs the datagen permission, and only approvers may change the priority or
    throughput."""
    run = await _locked_for(db, auditor, run_id, models.DatagenAction.EDIT)
    # A setting sent back as it was is no change, nor a choice only approvers may make.
    edited = {
        setting: value
        for setting, value in body.model_dump(exclude_none=True).items()
        if getattr(run, setting) != value
    }
    if not may_set_scheduling(auditor.actor):
        for setting in SCHEDULING_SETTINGS:
            if setting in edited:
                raise scheduling_forbidden(setting, ["body", setting])
    if edited.get("target_positions", 0) > run.target_positions:
        check_datagen_permission(auditor.actor, ["body", "target_positions"])
    changes: dict[str, JsonValue] = {}
    for setting, value in edited.items():
        changes[setting] = {"from": getattr(run, setting), "to": value}
        setattr(run, setting, value)
    if changes:
        auditor.datagen_run_change(
            models.AuditAction.DATAGEN_RUN_EDITED,
            run,
            details=changes,
            # As at its creation, a priority is an approver's call, so the log shows it.
            always_log="priority" in changes,
        )
    if "target_positions" in changes:
        await db.flush()  # so the History has the edit before the finish
        await datagen_batches.finish_if_done(db, services, run, services.clock.now())
    return await _commit_change(db, services, run)


@router.post("/{run_id}/workers/{worker_id}/retry")
async def retry_datagen_worker(
    run_id: int, worker_id: uuid.UUID, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> DatagenRun:
    """Clear a worker's Block from the Datagen run, so it may be given its Batches again.
    Open to the run's author, an Owner of its Engine and approvers."""
    run = await _find_run(db, run_id)
    if not may_retry(auditor.actor, run):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "retry-forbidden",
            "Only the run's author, an Owner of its Engine or an approver may retry it.",
        )
    await datagen_batches.retry_block(db, auditor, run, worker_id)
    return await _commit_change(db, services, run)


@router.get("/{run_id}/workers/{worker_id}/log")
async def get_datagen_log(run_id: int, worker_id: uuid.UUID, _: CurrentUser, db: Db) -> DatagenLog:
    """What the build, bench or datagen printed that Blocked the worker from the run."""
    block = await db.get(models.DatagenBlock, (run_id, worker_id))
    if block is None or block.log is None:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "datagen-log-not-found",
            f"Worker {worker_id} has no failure with a log on Datagen run {run_id}.",
        )
    return DatagenLog(log=block.log)


def _check_has_data(run: models.DatagenRun) -> None:
    """Refuse a call for the Training data of a run that has none."""
    if run.data_deleted_at is not None:
        raise Problem(
            HTTPStatus.GONE,
            "training-data-deleted",
            "The Datagen run's Training data was deleted.",
        )
    if not run.data_bytes:
        raise Problem(
            HTTPStatus.NOT_FOUND, "no-training-data", "The Datagen run has no Training data."
        )


_VIRIFORMAT = {"content": {"application/octet-stream": {}}}


@router.get(
    "/{run_id}/training-data",
    response_class=StreamingResponse,
    responses={
        HTTPStatus.OK: _VIRIFORMAT,
        HTTPStatus.PARTIAL_CONTENT: {
            **_VIRIFORMAT,
            "description": "The part of the file that `Range` asks for",
        },
    },
)
async def download_training_data(
    run_id: int,
    _: CurrentUser,
    db: Db,
    services: ServicesDep,
    range_: Annotated[str | None, Header(alias="Range")] = None,
    if_range: Annotated[str | None, Header(alias="If-Range")] = None,
) -> StreamingResponse:
    """The Training data of the Chunks accepted so far, as one viriformat file. It works
    while the run is going, and the file only ever grows at its end. So `Range:
    bytes=<length>-`, with the length of the copy you have, resumes a broken download or
    fetches just what was added since; it answers 416 when nothing was. Only restoring a
    backup of the instance breaks that, and changes the `ETag`: send the one you got as
    `If-Range` to get the whole file then."""
    run = await _find_run(db, run_id)
    _check_has_data(run)
    length = run.data_bytes
    restore_id = await db.scalar(select(models.InstanceState.restore_id))
    await db.commit()
    # The same however long the file has grown, as what a client has of it stays right, until
    # a restore takes it back to an earlier length, from which it may grow differently.
    etag = f'"datagen-run-{run_id}{"" if restore_id is None else f"-{restore_id}"}"'
    part = byte_ranges.requested(range_, length) if if_range in {None, etag} else None
    wanted = part or range(length)
    if (content := await services.training_data.read(run_id, length, wanted)) is None:
        raise Problem(
            HTTPStatus.GONE,
            "training-data-missing",
            "The Datagen run's Training data is no longer on the instance.",
        )
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'attachment; filename="plyforge-datagen-run-{run_id}.vf"',
        "Content-Length": str(len(wanted)),
        "ETag": etag,
    }
    if part is not None:
        headers["Content-Range"] = f"bytes {part.start}-{part.stop - 1}/{length}"
    return StreamingResponse(
        content,
        status_code=HTTPStatus.OK if part is None else HTTPStatus.PARTIAL_CONTENT,
        media_type="application/octet-stream",
        headers=headers,
    )


@router.delete("/{run_id}/training-data")
async def delete_training_data(
    run_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> DatagenRun:
    """Delete an ended Datagen run's Training data for good, keeping the run's record: its
    settings, counts and History. A Chunk still on its way is dropped. Open to the run's
    author and approvers."""
    run = await _locked_for(db, auditor, run_id, models.DatagenAction.DELETE_TRAINING_DATA)
    _check_has_data(run)
    auditor.datagen_run_change(
        models.AuditAction.DATAGEN_RUN_TRAINING_DATA_DELETED,
        run,
        details={"bytes": run.data_bytes},
    )
    mark_deleted(run, services.clock.now())
    await db.commit()
    await anyio.to_thread.run_sync(services.training_data.remove, run_id)
    await publish_datagen_run(db, services, run_id)
    return await _view(db, services, run)

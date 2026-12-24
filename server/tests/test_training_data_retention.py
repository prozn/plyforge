"""Training data retention: the age and total size that delete ended Datagen runs' Training
data, and the cap on all of it that pauses runs instead."""

from datetime import timedelta
from http import HTTPStatus
from types import SimpleNamespace
from typing import TYPE_CHECKING

import anyio
import pytest
from test_datagen_controls import act, delete_data, happened, view
from test_datagen_runs import (
    RUNS,
    THREE_GAMES,
    create_run,
    datagen,
    datagen_worker,
    download,
    lease,
    run_body,
    send_chunk,
    set_up_datagen,
)

from conftest import race
from plyforge.db import Database
from plyforge.training_data import TrainingDataStore

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

__all__ = ["datagen"]  # the fixture

SETTINGS = "/api/v1/instance/settings"
GB = 1024**3
# A Chunk of a little over 0.58 MB, so two take more than 1 MB.
BIG_GAMES = 900
BIG = THREE_GAMES * (BIG_GAMES // 3)


async def set_limits(instance: Instance, **limits: int | None) -> dict:
    response = await instance.client.patch(SETTINGS, json=limits)
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def played(instance: Instance, content: bytes = THREE_GAMES, games: int = 3) -> dict:
    """A running Datagen run with one Chunk, of `content`."""
    run = await create_run(instance.client, games_per_chunk=games)
    async with datagen_worker(instance) as worker:
        accepted = await send_chunk(worker, await lease(worker), 0, content)
        assert accepted.status_code == HTTPStatus.OK, accepted.text
    # Out of the way, so the next run's worker is offered that one.
    await act(instance.client, run, "pause")
    return run


async def deleted(instance: Instance, *runs: dict) -> list[bool]:
    return [(await view(instance, run))["data_deleted"] for run in runs]


async def test_the_age_limit_deletes_only_the_training_data_of_runs_that_ended_before_it(
    datagen: Instance,
) -> None:
    old = await played(datagen)
    recent = await played(datagen)
    going = await played(datagen)
    await act(datagen.client, old, "finish")
    datagen.clock.advance(timedelta(days=20))
    await act(datagen.client, recent, "cancel")
    datagen.clock.advance(timedelta(days=11))
    path = TrainingDataStore(datagen.data_dir / "training-data").path(old["id"])
    assert path.is_file()

    async with datagen.events(f"{RUNS}/{old['id']}/events") as stream:
        saved = await set_limits(datagen, training_data_retention_days=30)
        event = await stream.next_event()

    assert saved["training_data_retention_days"] == 30
    assert await deleted(datagen, old, recent, going) == [True, False, False]
    assert event["run"]["data_deleted"] is True
    assert not path.exists()
    gone = await download(datagen, old)
    assert (gone.status_code, gone.json()["type"]) == (HTTPStatus.GONE, "training-data-deleted")
    assert (await download(datagen, going)).content == THREE_GAMES
    # The instance did it, and the run keeps its record.
    assert (await happened(datagen, old))[-1] == (
        "training_data_deleted",
        None,
        {"bytes": len(THREE_GAMES)},
    )
    assert (await view(datagen, old))["games"] == 3


async def test_the_size_limit_deletes_the_runs_that_ended_first_never_one_still_going(
    datagen: Instance,
) -> None:
    # Created first, ended last.
    newer = await played(datagen, BIG, BIG_GAMES)
    older = await played(datagen, BIG, BIG_GAMES)
    await act(datagen.client, older, "finish")
    datagen.clock.advance(timedelta(hours=1))
    await act(datagen.client, newer, "finish")
    await set_limits(datagen, training_data_max_mb=1)
    at_save = await deleted(datagen, older, newer)

    # A run still going grows past the limit on its own.
    going = await create_run(datagen.client, games_per_chunk=BIG_GAMES)
    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        for index in range(2):
            told = await send_chunk(worker, batch, index, BIG)
            assert told.status_code == HTTPStatus.OK, told.text

    assert at_save == [True, False]
    assert await deleted(datagen, older, newer, going) == [True, True, False]
    after = await view(datagen, going)
    assert (after["state"], after["data_bytes"]) == ("running", 2 * len(BIG))


async def test_reaching_the_cap_pauses_queued_and_running_runs_and_deletes_nothing(
    datagen: Instance,
) -> None:
    await set_limits(datagen, training_data_cap_mb=1)
    ended = await played(datagen, BIG, BIG_GAMES)
    await act(datagen.client, ended, "finish")
    running = await create_run(datagen.client, games_per_chunk=BIG_GAMES)
    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        queued = await create_run(datagen.client)
        async with datagen.events(f"{RUNS}/{queued['id']}/events") as stream:
            await send_chunk(worker, batch, 0, BIG)
            event = await stream.next_event()
        told = await worker.report(batch["id"])
        nothing = await worker.request_batch(bench=False)

    assert (event["run"]["state"], event["run"]["pause_reason"]) == ("paused", "training_data_cap")
    for run in (running, queued):
        after = await view(datagen, run)
        assert (after["state"], after["pause_reason"]) == ("paused", "training_data_cap")
        assert (await happened(datagen, run))[-1] == (
            "paused",
            None,
            {"reason": "training_data_cap"},
        )
    assert told.json()["action"] == "stop"
    assert nothing is None
    assert await deleted(datagen, ended, running) == [False, False]
    # A new one waits as well.
    late = await create_run(datagen.client)
    assert (late["state"], late["pause_reason"]) == ("paused", "training_data_cap")
    assert [what for what, _, _ in await happened(datagen, late)] == ["created", "paused"]


@pytest.mark.parametrize("freed_by", ["a deletion", "a higher cap"])
async def test_a_run_resumes_only_once_training_data_is_under_the_cap(
    datagen: Instance, freed_by: str
) -> None:
    ended = await played(datagen, BIG, BIG_GAMES)
    await act(datagen.client, ended, "finish")
    await played(datagen, BIG, BIG_GAMES)
    run = await create_run(datagen.client)
    # Lowering the cap to what is stored already reaches it.
    await set_limits(datagen, training_data_cap_mb=1)

    refused = await datagen.client.post(f"{RUNS}/{run['id']}/resume")
    still = await view(datagen, run)
    if freed_by == "a deletion":
        assert (await delete_data(datagen.client, ended)).status_code == HTTPStatus.OK
    else:
        await set_limits(datagen, training_data_cap_mb=2)
    waiting = await view(datagen, run)
    resumed = await act(datagen.client, run, "resume")

    assert (refused.status_code, refused.json()["type"]) == (
        HTTPStatus.CONFLICT,
        "training-data-cap-reached",
    )
    # Freeing space resumes nothing by itself.
    assert still["state"] == waiting["state"] == "paused"
    assert (resumed["state"], resumed["pause_reason"]) == ("pending", None)


async def test_the_pause_reason_goes_when_the_run_ends(datagen: Instance) -> None:
    await played(datagen, BIG * 2, BIG_GAMES * 2)
    run = await create_run(datagen.client)
    await set_limits(datagen, training_data_cap_mb=1)

    cancelled = await act(datagen.client, run, "cancel")

    assert (cancelled["state"], cancelled["pause_reason"]) == ("cancelled", None)


async def test_a_run_resumed_as_a_chunk_reaches_the_cap_is_paused(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """The resume reads the total before the Chunk counts, and commits after."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await set_up_datagen(instance, stub_engine)
        await set_limits(instance, training_data_cap_mb=1)
        run = await create_run(instance.client)
        await act(instance.client, run, "pause")
        going = await create_run(instance.client, games_per_chunk=BIG_GAMES * 2)
        async with datagen_worker(instance) as worker:
            batch = await lease(worker)
            resumed, accepted = await race(
                own_database,
                "SELECT 1 FROM datagen_runs ORDER BY id LIMIT 1 FOR UPDATE",
                lambda: instance.client.post(f"{RUNS}/{run['id']}/resume"),
                lambda: send_chunk(worker, batch, 0, BIG * 2),
                at="FROM datagen_runs",
            )
        after = [await view(instance, each) for each in (run, going)]

    assert (resumed.status_code, accepted.status_code) == (HTTPStatus.OK, HTTPStatus.OK)
    assert [each["pause_reason"] for each in after] == ["training_data_cap"] * 2


async def test_a_run_created_as_a_chunk_reaches_the_cap_is_paused(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """The creation reads the total before the Chunk counts, and commits after."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await set_up_datagen(instance, stub_engine)
        await set_limits(instance, training_data_cap_mb=1)
        await create_run(instance.client, games_per_chunk=BIG_GAMES * 2)
        async with datagen_worker(instance) as worker:
            batch = await lease(worker)
            created, accepted = await race(
                own_database,
                # The new run's author, which its foreign key checks.
                "SELECT 1 FROM users FOR UPDATE",
                lambda: instance.client.post(RUNS, json=run_body()),
                lambda: send_chunk(worker, batch, 0, BIG * 2),
                at="INSERT INTO datagen_runs",
            )
        after = await view(instance, created.json())

    assert (created.status_code, accepted.status_code) == (HTTPStatus.CREATED, HTTPStatus.OK)
    assert after["pause_reason"] == "training_data_cap"


async def test_the_cap_starts_at_half_the_free_space_and_stays_when_that_changes(
    start_instance: StartInstance, monkeypatch: pytest.MonkeyPatch
) -> None:
    def leave_free(gb: int) -> None:
        disk = SimpleNamespace(total=100 * GB, used=(100 - gb) * GB, free=gb * GB)
        monkeypatch.setattr("shutil.disk_usage", lambda _: disk)

    leave_free(40)
    async with start_instance() as first:
        await first.create_first_admin()
        fresh = (await first.client.get(SETTINGS)).json()
        cookies = first.client.cookies
    leave_free(10)
    async with start_instance() as again:
        again.client.cookies = cookies
        restarted = (await again.client.get(SETTINGS)).json()

    assert fresh["training_data_retention_days"] is None
    assert fresh["training_data_max_mb"] is None
    assert fresh["training_data_cap_mb"] == restarted["training_data_cap_mb"] == 20 * 1024


async def test_the_limits_are_applied_as_time_passes_with_nothing_else_going_on(
    start_instance: StartInstance, stub_engine: StubEngineRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every hour on a real instance."""
    monkeypatch.setattr("plyforge.app.RETENTION_SECONDS", 0.05)
    async with start_instance() as instance:
        await set_up_datagen(instance, stub_engine)
        await set_limits(instance, training_data_retention_days=30)
        run = await played(instance)
        await act(instance.client, run, "finish")
        async with instance.events(f"{RUNS}/{run['id']}/events") as stream:
            instance.clock.advance(timedelta(days=30))
            with anyio.fail_after(10):
                event = await stream.next_event()

    assert event["run"]["data_deleted"] is True

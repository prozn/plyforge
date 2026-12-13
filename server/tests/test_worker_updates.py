"""A real worker loop meeting an instance on another version.

The worker relaunches as the instance's version through a fake relaunch that raises
`Relaunched`, the way the real one never returns. `Upgraded` stands between the worker
and the instance: it makes the instance report another version from a chosen moment,
as an upgrade does, and can make the worker send an older protocol version.
"""

import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING, NoReturn

import anyio
import httpx2
import pytest

from plyforge_protocol import PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER, SERVER_VERSION_HEADER
from plyforge_worker.update import RelaunchError

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

NEW_VERSION = "0.2.0"


class Relaunched(Exception):  # named for what happened, as the real one
    def __init__(self, version: str) -> None:
        super().__init__(version)
        self.version = version


def relaunch(version: str) -> NoReturn:
    raise Relaunched(version)


class Upgraded(httpx2.AsyncBaseTransport):
    """The instance, reporting `server_version` once it is set, and seeing the worker's
    calls carry `protocol_version` once that is. Counts the calls refused with
    `upgrade-required`."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner
        self.server_version: str | None = None
        self.protocol_version: int | None = None
        self.refused = 0
        self._refusal = anyio.Event()

    async def refusals(self, count: int) -> None:
        """Wait until at least `count` calls were refused for their protocol."""
        while self.refused < count:
            await self._refusal.wait()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.protocol_version is not None:
            request.headers[PROTOCOL_VERSION_HEADER] = str(self.protocol_version)
        response = await self._inner.handle_async_request(request)
        if self.server_version is not None:
            response.headers[SERVER_VERSION_HEADER] = self.server_version
        if response.status_code == HTTPStatus.UPGRADE_REQUIRED:
            self.refused += 1
            self._refusal.set()
            self._refusal = anyio.Event()
        return response


async def test_a_worker_finishes_its_batch_then_relaunches_as_the_instances_version(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    upgraded = Upgraded(instance.transport)

    async with start_worker(token, threads=2, transport=upgraded, relaunch=relaunch) as worker:
        # The instance is upgraded once the worker has said hello: its Batch shows it.
        upgraded.server_version = NEW_VERSION
        assert await worker.work_once() is None  # played the Batch
        with pytest.raises(Relaunched) as relaunched:
            await worker.work_once()

    assert relaunched.value.version == NEW_VERSION
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert (test["state"], test["results"]["games"]) == ("finished", 12)


async def test_with_auto_update_off_a_worker_on_another_version_keeps_working(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    upgraded = Upgraded(instance.transport)
    upgraded.server_version = NEW_VERSION

    async with start_worker(token, threads=2, transport=upgraded, auto_update=False) as worker:
        assert await worker.work_once() is None  # played the Batch
        assert await worker.work_once() is not None  # no work left; asks again later

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"


async def test_a_worker_that_cant_relaunch_keeps_working_as_it_is(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    """Rather than exiting into a service manager that would start it, and fail, again."""
    test_id = await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    upgraded = Upgraded(instance.transport)
    upgraded.server_version = NEW_VERSION  # from its hello on
    attempts: list[str] = []

    def cant_relaunch(version: str) -> NoReturn:
        """As when uvx can't get the version: it isn't on PyPI, or the network is down."""
        attempts.append(version)
        raise RelaunchError(f"uvx can't get plyforge-worker {version}")

    async with start_worker(token, threads=2, transport=upgraded, relaunch=cant_relaunch) as worker:
        assert await worker.work_once() is None  # tried to relaunch, then played the Batch
        assert await worker.work_once() is not None  # no work left; it waits to retry
    assert attempts == [NEW_VERSION]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"


async def test_a_worker_refused_for_its_protocol_relaunches_at_once(
    instance: Instance, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    upgraded = Upgraded(instance.transport)

    async with start_worker(token, threads=2, transport=upgraded, relaunch=relaunch) as worker:
        upgraded.server_version = NEW_VERSION
        upgraded.protocol_version = PROTOCOL_VERSION - 1
        # Raised through the worker's task groups, as the real relaunch never returns.
        with (
            anyio.fail_after(10),
            pytest.RaisesGroup(Relaunched, flatten_subgroups=True) as relaunched,
        ):
            await worker.run()

    [error] = relaunched.value.exceptions
    assert isinstance(error, Relaunched)
    assert error.version == NEW_VERSION
    assert upgraded.refused == 1


async def test_with_auto_update_off_a_refused_worker_keeps_asking_and_needs_upgrade(
    instance: Instance, start_worker: StartWorker
) -> None:
    """It keeps calling, so it shows as connected, needing an upgrade, rather than
    going quiet and showing as Offline."""
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    upgraded = Upgraded(instance.transport)
    worker_id = uuid.uuid4()

    async with start_worker(
        token,
        threads=2,
        transport=upgraded,
        worker_id=worker_id,
        auto_update=False,
    ) as worker:
        upgraded.server_version = NEW_VERSION
        upgraded.protocol_version = PROTOCOL_VERSION - 1
        # Asks again almost at once, not in 2 minutes: the test waits for the refusals.
        worker.upgrade_retry_seconds = 0.01
        with anyio.fail_after(10):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.run)
                await upgraded.refusals(3)
                tasks.cancel_scope.cancel()

    row = (await instance.client.get(f"/api/v1/workers/{worker_id}")).json()
    assert row["state"] == "idle"
    assert row["problems"][0] == "needs_upgrade"

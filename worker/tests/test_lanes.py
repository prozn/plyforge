"""Sharing a worker's CPUs out to Lanes: which are asked for when, and what a failure or
a step that needs the whole worker does to the others.

The instance and the Batches are fakes: `Script` offers Lanes in turn and plays each
Batch until the test ends it. `server/tests/test_lane_worker.py` has the whole worker.
"""

from typing import TYPE_CHECKING

import anyio
import pytest
from fake_batch import batch

from plyforge_protocol import BatchOffer, CpuSet, ProblemType
from plyforge_worker.games import GamesError
from plyforge_worker.instance import InstanceProblem
from plyforge_worker.lanes import Lanes

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from plyforge_protocol import Batch

pytestmark = pytest.mark.anyio

# Never waited for in full: a test that would wait this long has failed.
LONG = 60.0
# A rest that tests do wait for. Only ever checked as the least time taken, so a slow
# machine can't fail them.
REST = 0.05


def cpus(*numbers: int) -> CpuSet:
    return CpuSet(threads=len(numbers), cpu_list=list(numbers))


class Script:
    """An instance that answers each request with the next of `offers`, Batch n being the
    n-th, from 1, and then has no work. Records the CPUs of every request in `asked`,
    and the Batches it said are playing in `playing`."""

    def __init__(self, *offers: CpuSet | Exception | None) -> None:
        self._offers = list(offers)
        self.asked: list[CpuSet] = []
        self.playing: list[list[int]] = []
        self._changed = anyio.Event()
        self._ends: dict[int, anyio.Event] = {}
        self._errors: dict[int, Exception] = {}
        self._leased = 0

    async def request(self, free: CpuSet, playing: list[int]) -> BatchOffer:
        self.asked.append(free)
        self.playing.append(playing)
        self._notify()
        offer = self._offers.pop(0) if self._offers else None
        if isinstance(offer, Exception):
            raise offer
        if offer is None:
            return BatchOffer(retry_after=LONG)
        self._leased += 1
        self._ends[self._leased] = anyio.Event()
        return BatchOffer(batch=batch(id=self._leased, lane=offer.model_dump(), concurrency=1))

    async def play(self, played: Batch) -> None:
        await self._ends[played.id].wait()
        if (error := self._errors.get(played.id)) is not None:
            raise error

    def end(self, number: int, error: Exception | None = None) -> None:
        """Batch `number` is done, or fails with `error`."""
        if error is not None:
            self._errors[number] = error
        self._ends[number].set()

    def _notify(self) -> None:
        self._changed.set()
        self._changed = anyio.Event()

    async def requests(self, count: int) -> None:
        """Wait until the worker has asked `count` times."""
        while len(self.asked) < count:
            await self._changed.wait()


async def nothing_due() -> bool:
    return False


async def run(
    script: Script,
    during: Callable[[], Awaitable[None]],
    worker: CpuSet,
    *,
    step_due: Callable[[], Awaitable[bool]] = nothing_due,
    rest_seconds: float = LONG,
) -> float | None:
    """`Lanes.work` on the `worker`'s CPUs, with `during` running beside it."""
    lanes = Lanes(
        worker,
        request=script.request,
        play=script.play,
        step_due=step_due,
        rest_seconds=rest_seconds,
    )
    result: list[float | None] = []
    failure: list[Exception] = []

    async def work() -> None:
        try:
            result.append(await lanes.work())
        except Exception as error:  # raised again outside the task group
            failure.append(error)

    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(work)
            await during()
    if failure:
        raise failure[0]
    return result[0]


async def test_a_lane_is_leased_again_while_the_others_play() -> None:
    script = Script(cpus(0), cpus(2), cpus(0))

    async def during() -> None:
        await script.requests(2)
        script.end(1)
        await script.requests(3)
        script.end(2)
        await script.requests(4)  # CPU 2 is free, but there is no more work
        script.end(3)

    assert await run(script, during, cpus(0, 2)) is None
    assert script.asked == [cpus(0, 2), cpus(2), cpus(0), cpus(2)]


async def test_where_the_worker_cant_pin_its_free_cpus_are_counted() -> None:
    script = Script(CpuSet(threads=2), CpuSet(threads=2), None)

    async def during() -> None:
        await script.requests(3)
        script.end(1)
        await script.requests(4)
        script.end(2)

    await run(script, during, CpuSet(threads=5))

    assert [free.threads for free in script.asked] == [5, 3, 1, 3]


async def test_with_no_work_at_all_it_says_how_long_to_wait() -> None:
    script = Script()

    assert await run(script, lambda: script.requests(1), cpus(0, 1)) == LONG
    assert script.asked == [cpus(0, 1)]


async def test_while_a_step_is_due_finished_lanes_wait_for_the_others() -> None:
    script = Script(cpus(0), cpus(1), cpus(0))
    due = False

    async def during() -> None:
        nonlocal due
        await script.requests(2)
        due = True
        script.end(1)
        await anyio.wait_all_tasks_blocked()
        script.end(2)

    async def step_due() -> bool:
        return due

    assert await run(script, during, cpus(0, 1), step_due=step_due) is None
    assert len(script.asked) == 2  # noqa: PLR2004  # one a Lane


async def test_a_failed_check_for_steps_is_raised_once_every_lane_is_done() -> None:
    script = Script(cpus(0), cpus(1))
    finished = False

    async def during() -> None:
        nonlocal finished
        await script.requests(1)
        await anyio.wait_all_tasks_blocked()
        finished = True
        script.end(1)

    async def step_due() -> bool:
        raise OSError("can't run the compiler")

    with pytest.raises(OSError, match="can't run the compiler"):
        await run(script, during, cpus(0, 1), step_due=step_due)
    assert finished


async def test_cpus_freed_during_the_check_for_steps_are_asked_for_too() -> None:
    script = Script(cpus(0), cpus(1), cpus(2), cpus(0, 1))
    checking, checked = anyio.Event(), anyio.Event()

    async def step_due() -> bool:
        if len(script.asked) == 3:  # noqa: PLR2004  # the first Lane is done
            checking.set()
            await checked.wait()
        return False

    async def during() -> None:
        await script.requests(3)
        script.end(1)
        await checking.wait()
        script.end(2)
        await anyio.wait_all_tasks_blocked()
        checked.set()
        await script.requests(4)
        script.end(3)
        script.end(4)

    await run(script, during, cpus(0, 1, 2), step_due=step_due)
    assert script.asked[3] == cpus(0, 1)


async def test_a_lane_whose_games_fail_rests_while_the_others_play_on() -> None:
    script = Script(cpus(0), cpus(1), cpus(0), None)

    async def during() -> None:
        await script.requests(2)
        failed = anyio.current_time()
        script.end(1, GamesError("fastchess exited with 1", "log"))
        await script.requests(3)
        assert anyio.current_time() - failed >= REST * 0.9  # less the clock's rounding
        script.end(3)
        await script.requests(4)
        script.end(2)

    assert await run(script, during, cpus(0, 1), rest_seconds=REST) is None
    assert script.asked[2] == cpus(0)
    # The failed Batch is no longer played, though it is older than the other.
    assert script.playing == [[], [1], [2], [2]]


async def test_the_only_lanes_failure_is_raised() -> None:
    script = Script(cpus(0, 1))

    async def during() -> None:
        await script.requests(1)
        script.end(1, GamesError("fastchess exited with 1", "log"))

    with pytest.raises(GamesError):
        await run(script, during, cpus(0, 1))


async def test_a_refused_request_beside_a_playing_lane_is_tried_again() -> None:
    busy = InstanceProblem(503, "about:blank", "busy")
    script = Script(cpus(0), busy, cpus(1))

    async def during() -> None:
        await script.requests(3)
        script.end(1)
        script.end(2)

    assert await run(script, during, cpus(0, 1), rest_seconds=REST) is None


@pytest.mark.parametrize("where", ["request", "lane"])
async def test_a_refusal_of_the_worker_is_raised_once_every_lane_is_done(where: str) -> None:
    refusal = InstanceProblem(409, ProblemType.HELLO_REQUIRED, "say hello")
    script = Script(cpus(0), refusal if where == "request" else cpus(1), cpus(0))
    finished = False

    async def during() -> None:
        nonlocal finished
        await script.requests(2)
        if where == "lane":
            script.end(2, refusal)
        await anyio.wait_all_tasks_blocked()
        finished = True
        script.end(1)

    with pytest.raises(InstanceProblem) as raised:
        await run(script, during, cpus(0, 1))

    assert raised.value is refusal
    assert finished
    assert len(script.asked) == 2  # noqa: PLR2004  # nothing more was leased

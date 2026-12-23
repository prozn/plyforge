"""Getting a call about a Batch to the instance, however long the instance can't take it."""

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2

from plyforge_protocol import ProblemType
from plyforge_worker.instance import InstanceProblem

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from plyforge_protocol import Disabled

logger = logging.getLogger(__name__)

# The longest wait between two tries at reaching the instance.
MAX_BACKOFF_SECONDS = 300.0
# A call is retried soon at first: a lost answer or a restart is usually brief.
_FIRST_RETRY_SECONDS = 0.1
# Problems that mean the Batch is no longer this worker's: it drops the Batch.
BATCH_GONE = frozenset({ProblemType.LEASE_EXPIRED, ProblemType.BATCH_NOT_FOUND})


class Undelivered(Exception):  # it says what became of the call
    """The instance couldn't take a call in the time it was given."""


def _retryable(problem: InstanceProblem) -> bool:
    """Whether the instance may take the same call later: it is busy or failing."""
    return (
        problem.status == HTTPStatus.TOO_MANY_REQUESTS
        or problem.status >= HTTPStatus.INTERNAL_SERVER_ERROR
    )


def log_disabled(disabled: Disabled, wait: float | None = None) -> None:
    """Say that the instance disabled this worker, by whom and why, which only someone
    re-enabling it there undoes."""
    then = f"; asking again in {wait / 60:.0f} min" if wait is not None else ""
    logger.warning("This worker is disabled by %s: %s%s", disabled.by, disabled.reason, then)


async def deliver[T](
    batch_id: int,
    what: str,
    send: Callable[[], Awaitable[T]],
    *,
    give_up_after: float | None = None,
) -> T | None:
    """`send()`'s answer, retrying with backoff for as long as the instance can't
    take the call: it can't be reached, or it is busy or failing. With
    `give_up_after`, raises Undelivered when a try fails that many seconds or more after the
    first began.

    Returns None when the Batch is no longer this worker's, such as after its lease
    ran out. Raises any other problem.
    """
    backoff = _FIRST_RETRY_SECONDS
    started = anyio.current_time()
    while True:
        try:
            return await send()
        except InstanceProblem as problem:
            if problem.type in BATCH_GONE:
                logger.warning("Batch %d: dropped, %s", batch_id, problem.detail)
                return None
            if not _retryable(problem):
                raise
            failed = f"{what} failed ({problem})"
        except httpx2.TransportError as error:
            failed = f"can't reach the instance ({error})"
        wait = backoff
        if give_up_after is not None:
            left = started + give_up_after - anyio.current_time()
            if left <= 0:
                raise Undelivered(failed)
            wait = min(wait, left)  # one last try when the time is up
        logger.warning("Batch %d: %s; retrying", batch_id, failed)
        await anyio.sleep(wait)
        backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)

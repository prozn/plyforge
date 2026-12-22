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

logger = logging.getLogger(__name__)

# The longest wait between two tries at reaching the instance.
MAX_BACKOFF_SECONDS = 300.0
# A call is retried soon at first: a lost answer or a restart is usually brief.
_FIRST_RETRY_SECONDS = 0.1
# Problems that mean the Batch is no longer this worker's: it drops the Batch.
BATCH_GONE = frozenset({ProblemType.LEASE_EXPIRED, ProblemType.BATCH_NOT_FOUND})


def _retryable(problem: InstanceProblem) -> bool:
    """Whether the instance may take the same call later: it is busy or failing."""
    return (
        problem.status == HTTPStatus.TOO_MANY_REQUESTS
        or problem.status >= HTTPStatus.INTERNAL_SERVER_ERROR
    )


async def deliver[T](batch_id: int, what: str, send: Callable[[], Awaitable[T]]) -> T | None:
    """`send()`'s answer, retrying with backoff for as long as the instance can't
    take the call: it can't be reached, or it is busy or failing.

    Returns None when the Batch is no longer this worker's, such as after its lease
    ran out. Raises any other problem.
    """
    backoff = _FIRST_RETRY_SECONDS
    while True:
        try:
            return await send()
        except InstanceProblem as problem:
            if problem.type in BATCH_GONE:
                logger.warning("Batch %d: dropped, %s", batch_id, problem.detail)
                return None
            if not _retryable(problem):
                raise
            logger.warning("Batch %d: %s failed (%s); retrying", batch_id, what, problem)
        except httpx2.TransportError as error:
            logger.warning("Batch %d: can't reach the instance (%s); retrying", batch_id, error)
        await anyio.sleep(backoff)
        backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)

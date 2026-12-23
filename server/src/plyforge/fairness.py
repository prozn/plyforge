"""Which work a worker is offered first, OpenBench's rule. Pure functions, no database.

Only the highest priority level counts. Within it, each piece of work's ratio is the
threads its workers would have with this one added, over its throughput, and the worker
joins the one with the lowest. It stays on its current work instead while that is within
25% of fair, so it doesn't rebuild engines for a small gain.
"""

import enum
import itertools
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

# A worker stays on its current work while its ratio is under this many times fair,
# unless some other work's is under STARVED times fair.
STICKY = 1.25
STARVED = 0.75


class WorkKind(enum.StrEnum):
    """A kind of work that workers are shared across. A tie goes to the kind listed first:
    Datagen runs fill the workers that tests leave idle."""

    TEST = "test"
    DATAGEN = "datagen"


_KIND_ORDER = list(WorkKind)


@dataclass(frozen=True)
class WorkId:
    """Which piece of work: IDs are unique only within a kind."""

    kind: WorkKind
    id: int


@dataclass(frozen=True)
class Candidate:
    """A piece of work the worker may play and that has some free to lease."""

    work: WorkId
    priority: int
    throughput: int
    # The threads of the other workers playing it now.
    threads: int


def offer_order(
    candidates: Iterable[Candidate], threads: int, current: WorkId | None
) -> list[WorkId]:
    """The candidates' work in the order to offer it to a worker of `threads` whose
    current work is `current`: by priority level, highest first, and within a level its
    current work first if it is near enough fair, then by ratio, ties going to a
    test before a Datagen run, then to the older. Later levels matter only when the earlier
    ones' free work is gone before the worker can lease it."""
    order: list[WorkId] = []
    by_priority = sorted(candidates, key=lambda c: -c.priority)
    for _, group in itertools.groupby(by_priority, key=lambda c: c.priority):
        level = list(group)
        ratios = {c.work: (c.threads + threads) / c.throughput for c in level}
        fair = (sum(c.threads for c in level) + threads) / sum(c.throughput for c in level)
        ranked = sorted(
            ratios, key=lambda work: (ratios[work], _KIND_ORDER.index(work.kind), work.id)
        )
        lowest = ratios[ranked[0]]
        if current in ratios and lowest / fair > STARVED and ratios[current] / fair < STICKY:
            ranked.remove(current)
            ranked.insert(0, current)
        order.extend(ranked)
    return order

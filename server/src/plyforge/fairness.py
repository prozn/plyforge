"""Which test a worker is offered first, OpenBench's rule. Pure functions, no database.

Only the highest priority level counts. Within it, each test's ratio is the threads its
workers would have with this one added, over its throughput, and the worker joins the
test with the lowest. It stays on its current test instead while that one is within 25%
of fair, so it doesn't rebuild engines for a small gain.
"""

import itertools
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

# A worker stays on its current test while its ratio is under this many times fair,
# unless some test's is under STARVED times fair.
STICKY = 1.25
STARVED = 0.75


@dataclass(frozen=True)
class Candidate:
    """A test the worker may play and has free pairs."""

    test_id: int
    priority: int
    throughput: int
    # The threads of the other workers playing it now.
    threads: int


def offer_order(candidates: Iterable[Candidate], threads: int, current: int | None) -> list[int]:
    """The candidates' test IDs in the order to offer them to a worker of `threads`
    whose current test is `current`: by priority level, highest first, and within a
    level its current test first if it is near enough fair, then by ratio, ties going
    to the older test. Later levels matter only when the earlier ones' pairs are gone
    before the worker can lease them."""
    order: list[int] = []
    by_priority = sorted(candidates, key=lambda c: -c.priority)
    for _, group in itertools.groupby(by_priority, key=lambda c: c.priority):
        level = list(group)
        ratios = {c.test_id: (c.threads + threads) / c.throughput for c in level}
        fair = (sum(c.threads for c in level) + threads) / sum(c.throughput for c in level)
        ranked = sorted(ratios, key=lambda test_id: (ratios[test_id], test_id))
        lowest = ratios[ranked[0]]
        if current in ratios and lowest / fair > STARVED and ratios[current] / fair < STICKY:
            ranked.remove(current)
            ranked.insert(0, current)
        order.extend(ranked)
    return order

# A test keeps running totals, and never loads all its Batches

A test's row holds the totals of every Batch's latest report: the pentanomial, wins, losses, draws and endings, and whether any worker has built its engines. Storing a report changes them by the difference from that Batch's last report, in the same transaction and under the test's row lock, which every report already takes. The row also holds `pairs_settled`, below which every pair is finished, so an offer looks for free pairs only among the Batches that reach past it. Whatever else needs a test's Batches queries only the ones it needs, or has the database add them up. `Test` has no relationship to its Batches or their PGN files, so none can be loaded by accident.

Before this, reading a test loaded every Batch it had ever had, and each report did that several times while holding the test's lock. Since SPSA tests play one Batch per game slot ([ADR 0008](0008-spsa-plays-one-perturbation-per-game-slot.md)), 64 slots add about 250 Batches an hour and send at least two reports a second. With all 64 reporting at once, one report took 0.05 s on a new test, 0.5 s after 3,000 Batches and 2 s after 12,000. Reports then arrived faster than they could be stored. Each one waiting for the lock held a database connection, so the pool ran out and every page failed. With the totals a report takes about 0.05 s after 12,000 Batches and 0.08 s after 60,000.

## Considered Options

- **A bigger connection pool, or fewer timed reports** (#295): both only delay the failure, since the cost of a report still grows.
- **Totals per worker too**, for its pace and its time-loss count: these are still added up from its Batches by the database, which is why a report still slows a little. It is cheap at the sizes above, and a restart or Retry resets the time-loss count, which stored totals would have to follow.

## Consequences

- The Batches stay the source of truth, and the totals can be worked out again from them, as migration 0052 does. Store a Batch's report only through `Test.count_report`: setting its results directly leaves the totals wrong.
- `pairs_settled` may lag behind, never run ahead. Only an offer moves it, over finished pairs, which never become unfinished.

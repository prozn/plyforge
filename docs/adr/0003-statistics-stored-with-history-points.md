# Statistics are stored with each history point, not derived on every read

Each history point stores the statistics of its counts, worked out once when its report arrives: the plain Elo, its error, the LOS and nElo for every test, and for SPRT tests the LLR and the median-unbiased Elo, its interval and LOS. The stats block reads them from the test's latest point. Only the SPRT ETA is worked out on read, because it depends on the pairs the test has left, and it starts from the stored LLR. This departs from the research's advice to store the raw counts and derive everything else (`docs/research/sprt-elo-maths.md`, §8). Workers report every 30 seconds, so a long SPRT gathers tens of thousands of points. Deriving them on every history request, live event and dashboard row costs seconds of LLR and median-unbiased maths per read, for values that never change once their counts are fixed.

## Considered Options

- **Derive on every read**, as the research recommends: always consistent with the current `plyforge.stats`, but the cost grows with every report.
- **An in-memory cache** (ADR 0002 allows one process): lost on restart, and keeping it correct is more work than storing the values.

## Consequences

- The counts stay on every point and remain the source of truth. When a formula in `plyforge.stats` changes, a migration must work the stored values out again from them, or old points keep the old figures.
- A test's results and its latest point always have the same counts: a point is added whenever the counts grow, and never after an SPRT's verdict freezes them. Anything that changes a test's counts without adding a point breaks the stats block.
- Stored values make reads cheap but not small: the size of a long history response is a separate problem, solved by thinning, not by this decision.

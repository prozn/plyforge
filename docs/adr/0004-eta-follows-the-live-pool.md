# A test's ETA follows the workers playing it, not its past rate

A test's ETA is a time: the pairs it still needs divided by the pace of the workers holding live Batches on it. A Fixed-games test needs the pairs it hasn't finished. An SPRT needs the Brownian-model estimate of `stats.eta`, capped at the pairs left under its maximum games. Each live Batch that still has unfinished pairs adds a pair rate to the pool, and the rates are summed:

```
rate = (finished + concurrency) / (elapsed + pair_seconds(tc))
```

`finished` counts the finished pairs of every Batch the worker has played on the test, and `elapsed` sums the time from handing each out to its latest report. This is a gamma-Poisson estimate. Its prior is one round of pairs on every slot at the nominal pace, `concurrency / pair_seconds(tc)` (`plyforge.time_control`). `pair_seconds` assumes each side plays 60 moves: using its whole clock, its whole movetime on every move, its nodes at the test's Reference NPS, or a guessed second a move at a fixed depth. Before #159 a nominal pair counted as at least a second; now the floor applies only to a test stored before time controls were checked whose time control gives no time at all, so a short movetime or few nodes keeps its true nominal pace. So a worker that joins shortens the ETA as soon as it holds a Batch, before its first report. One that drops off lengthens the ETA once its lease runs out. A lease running out sends no event, so the dashboard and test page also refresh each minute to pick it up. As pairs finish, the worker's measured pace outweighs the prior. The ETA changes only when a Batch is handed out, reported on or runs out, never as time passes between reports, so a short gap doesn't make it jump. A worker's next Batch keeps the pace its earlier ones showed, so moving on to it doesn't pull the ETA back toward the nominal pace.

The ETA is unknown, and shown as "–", when no worker holds a live Batch on the test (queued, paused or between Batches) and once it has finished. An SPRT also has no ETA before 100 pairs. The plug-in estimate ignores the uncertainty in the observed score, so early on it swings by orders of magnitude (`docs/research/sprt-elo-maths.md`, §6).

### Batch sizing uses the same pace

Batches are sized from this rate too (#159). A worker's next Batch is as many whole pairs a slot as it plays in the instance's Batch length at its measured pace on the test, at least one a slot. Before its first report on the test that is the nominal pace, as before. Sizing from the nominal pace alone was fine for clocks, where engines use a fairly steady share of their time, but a fixed depth has no nominal pace worth the name: its guessed second a move can be off by orders of magnitude, so a depth test's Batches would run far over or under their length. Using the measured pace for every Time control keeps one rule, and corrects a clock test whose engines rarely use their whole clock as well.

## Considered Options

- **The test's own past rate** (pairs so far over time since it started): it ignores workers joining and leaving, and a test that waited in the queue looks slow forever.
- **Pool NPS or scaled bench**: no worker reports its speed yet. Once NPS scaling lands (#47), a worker's measured NPS against Reference NPS can sharpen the prior. The measured term stays as it is.
- **Batch sizing from the nominal pace only, with the measured pace for the ETA alone** (before #159): a fixed depth has no useful nominal pace, so its Batches would never fit their length.
- **Measured rate alone**: a joining worker counts for nothing until its first report, which can be minutes away while it builds.
- **Nominal rate alone**: it never learns that engines rarely use their whole clock, so it overstates how long every test takes.
- **Fishtest's prior blend for SPRTs** (expected games pulled toward 95 000 with a Beta-CDF weight): its constants are tied to Fishtest's book size and bounds, which Plyforge doesn't share. Withholding the time for the first 100 pairs is simpler and honest about the noise.

## Consequences

- Batches record when they were last reported on (`reported_at`). The migration fills it in for existing Batches with finished pairs from their lease, which every report set to run out one lease period later.
- Only a worker's newest live Batch counts. A worker that restarts takes a new Batch while its old lease is still live, and counting both would double its slots. [ADR 0008](0008-spsa-plays-one-perturbation-per-game-slot.md) narrows this to a worker's newest live Batch on each Lane.
- The ETA is worked out on read from what each worker has played of the test, added up by the database ([ADR 0009](0009-tests-keep-running-totals.md)), plus one query for the Batches being played, both shared by every test a read shows. The fairness rule, the dashboard totals and the workers page use the same query. This widens ADR 0003's "only the SPRT ETA is worked out on read": the pace is cheap arithmetic over a test's Batches, not statistics over its history. The dashboard's games per minute sums the same rates over every live Batch.

## Datagen runs

A Datagen run's ETA follows the live pool too. It is the positions still wanted, over the positions a game has held so far, times the games a second its workers play: the threads of the live Batches on it, at the recent pace of one thread. That pace comes from the run's newest Batches with an accepted Chunk (20 of them), whichever workers played them. Each thread plays a Chunk at a time, so a Batch is counted in whole rounds of a Chunk a thread: counting only the Chunks that arrived would make the ETA jump up at the start of each round and fall back as the rest came in.

There is no nominal prior. How long an engine takes over a game depends on its node limits and adjudication, so the ETA is unknown until the first Chunk is accepted. As for a Test, it is unknown while no worker holds a live Batch.

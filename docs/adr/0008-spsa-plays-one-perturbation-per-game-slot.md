# SPSA plays one Perturbation per game slot, drawn when it starts

On an SPSA test each game slot of a worker is its own Lane: one game's slots, so one slot for single-threaded engines. A Lane leases its own Batch of whole Perturbations and plays them one at a time, each as a fastchess run pinned to the Lane's CPUs. When its Batch is done it leases the next at once, without waiting for the worker's other Lanes. Each Perturbation is drawn when its Lane is about to play it: from the parameter values and schedule step current at that moment, not when the Batch is leased. The first goes out in the lease reply, and each later one in the reply to the report that finishes the one before; a retried report gets back the one already drawn. SPRT, Fixed-games and Datagen Batches take one Lane covering every slot, so they play as before through the same leasing and worker loop.

Before this, a worker played each Perturbation across all its slots and started the next only when the slowest game had ended. With 8 pairs per Perturbation on 8 slots that left about 20-31% of slot time idle, against about 3-6% for Fishtest and 2-3% for OpenBench ([research](../research/spsa-scheduling.md#4-core-utilisation)). With independent Lanes the only idle left is fastchess and engine start-up, and one report round trip, once per Perturbation. A Perturbation played by one slot lasts longer, though, so drawing a Batch's Perturbations at lease would make the later ones staler than before; drawing on demand keeps staleness at about Fishtest's ([§5](../research/spsa-scheduling.md#5-staleness), [§7.1](../research/spsa-scheduling.md#71-recommended-one-perturbation-per-slot-slots-independent-perturbations-drawn-when-started)). That is why the two changes are one decision.

**A worker plays its newest Batch on each Lane.** This narrows [ADR 0004](0004-eta-follows-the-live-pool.md#consequences), where only a worker's newest live Batch counts. The live thread counts that share workers between tests by Throughput count each live Batch at its own threads, the ETA and pool rate sum every Lane's Batch, and the workers page shows them all. Each request names the Batches the worker's Lanes still play, and a new lease supersedes the rest, so a restarted worker isn't counted twice. The instance doesn't work them out from the free CPUs, because a worker that can't pin only counts its CPUs.

**A worker plays one test at a time.** While any of its Lanes holds a live Batch, a free Lane is offered only that test, and only while the test is still the one the worker would be offered by Priority and Throughput, open and has free pairs, and the worker isn't Blocked from it. Otherwise the free Lane waits. So what runs on a worker stays predictable, and a non-SPSA Batch always finds every slot free. The cost is that a worker switching tests idles its Lanes one by one as their Batches end, at most one Batch length of partly idle slots.

## Considered Options

- **A pair pool, where each free slot takes the next pair**: freshest, and the least idle when slots share a Batch's end. But it starts fastchess and both engines once per pair rather than once per Perturbation, and its worker is the most complex. Once Lanes are independent its idle advantage is mostly gone ([§7.3](../research/spsa-scheduling.md#73-why-the-recommendation-changed)).
- **Overlapping Batches: one Batch per worker, with the next fetched when the first slot runs dry**: the worker holds two live Batches instead of one per Lane, so it needs the same server change to count more than one, with less symmetry.
- **Lanes sharing a Batch, each taking the next Perturbation**: the end-of-Batch wait stays at about 5-11% ([§4.3](../research/spsa-scheduling.md#43-one-perturbation-per-slot)).
- **Bigger Perturbations by default**: doubling games a slot halves the idle, but it changes the tuning to cover a scheduling flaw.
- **Lanes playing different tests at once**: more flexible at a switch, but a worker's load would no longer be one test's, and it mixes with the per-Core-class split that #160 keeps out of scope.

## Consequences

- A worker's pace on a test is its finished pairs over the sum of each Batch's elapsed time times its slots, so overlapping Lane Batches neither inflate nor deflate it. A Lane's Batch is sized from that pace with its own slots; without overlap this gives the numbers ADR 0004 gave.
- A test's automatic pairs per Perturbation becomes a fixed 8, OpenBench's default, instead of twice the Batch's concurrency, which would be 2 on a one-slot Lane.
- Each Lane benches its engines at its Batch's start while the other Lanes play, so the NPS factor is still measured at full load.
- A Lane waits for its report reply before starting its next Perturbation: one round trip per Perturbation, about every 5 minutes. No reserve Perturbation is held unless measured idle shows it is needed.
- A Perturbation never drawn costs nothing when its Batch expires; its pairs go out again like any unplayed pairs.
- The protocol version is bumped, and older workers are refused.

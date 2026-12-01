# fastchess pins single-threaded games on every architecture

A worker that knows which CPUs it plays on passes them to fastchess's `-use-affinity` for every single-threaded test, on ARM as on x86. Issue #50 and `docs/research/hybrid-cpus-and-affinity.md` said ARM Linux should play unpinned inside the worker's mask, because fastchess crashes there with "No cores available": ARM's `/proc/cpuinfo` has no `core id` or `physical id`.

That crash happens only when `-use-affinity` has no list. In fastchess v1.8.3-alpha, the `AffinityManager` reads the CPU topology only when it was given no CPUs. With a list, `setupSelectedCores` makes each listed CPU its own slot without reading `/proc/cpuinfo` ([affinity_manager.hpp](https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/app/src/affinity/affinity_manager.hpp)). Its Linux pinning is plain `sched_setaffinity` with nothing x86-specific in it ([affinity.hpp](https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/app/src/affinity/affinity.hpp)). The worker always gives a list, so ARM games can be pinned one slot per CPU like x86 ones, and on a big.LITTLE board with `--cores all` a game no longer moves between fast and slow cores partway through.

## Considered Options

- **Unpinned inside the mask on ARM, as the issue said**: avoids a crash that the worker's own list already avoids, and lets games migrate between core classes.

## Consequences

- fastchess still pins nothing when an engine has more than one thread, or when a Batch has more game slots than the worker's CPU list; those games run inside the hard mask alone.
- macOS still runs unpinned, since it can't pin at all.
- Not yet run on ARM hardware: the claim rests on reading fastchess's source. A fastchess upgrade should recheck that a list still skips the topology read.

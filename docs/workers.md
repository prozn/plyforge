# Running a worker

A worker builds the two revisions of a test, plays its games through fastchess and
reports the results to the instance. Team members run workers on their own machines.

Create a worker token on the instance's Worker tokens page, then start the worker:

```sh
uvx plyforge-worker --url https://plyforge.example --token plfw_…
```

The first run saves the URL, the token and a new worker ID, so later runs need no
arguments. To build engines the worker needs git, `make` and a C/C++ compiler.
`plyforge-worker --help` lists every option. Each option also has a matching
`PLYFORGE_*` environment variable.

The worker keeps its config, caches and pending uploads in its home directory,
`~/.plyforge-worker`. `--home` or `PLYFORGE_WORKER_HOME` puts it elsewhere.

## Versions

A worker keeps to its instance's version by itself. When the instance is on another
version, the worker finishes its Batch and relaunches as
`uvx plyforge-worker@<instance version>` with the same arguments.
`plyforge-worker --no-auto-update` turns this off, and the worker saves the setting;
`--auto-update` turns it back on. A worker that stays behind keeps getting work for as
long as the instance accepts its protocol version, shown as "Out of date" on the
Workers page. Once the instance stops accepting it, every call the worker makes is
refused and it is shown as "Needs upgrade" until it is upgraded.

Each worker release pins its own fastchess release, which it downloads on first use
and checks against its hash.

## PGN uploads

When a test saves PGNs, the worker queues compressed games under `pgns/pending` in its
home directory. It uploads one Batch at a time while play continues and resumes after
a restart. Each instance has its own queue. If it exceeds 512 MiB, the worker logs a
warning and drops the oldest uploads until it fits. Missing games in the download have
no effect on reported results.

## Docker image

For Linux hosts, `worker/Dockerfile` builds a worker image with gcc, clang (with
`llvm-profdata`), rustup, make and git; `just worker-image` builds it. It has
auto-update off by default: rebuild it at the instance's version to update it, or see
the Dockerfile's comments to turn auto-update on.

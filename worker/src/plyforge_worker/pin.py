"""Run a command on a CPU list, on Linux:

    python -m plyforge_worker.pin 0,2,4-7 fastchess ...

It sets its own affinity mask, which the command inherits across `exec`, then becomes
the command, keeping its process ID.
"""

import os
import sys

from plyforge_worker.cpus import CpuListError, parse_cpu_list

# The exit code for a command that couldn't start, as a shell gives it.
CANNOT_RUN = 126
# The CPU list and the command.
_MIN_ARGS = 2


def main(argv: list[str]) -> None:
    if len(argv) < _MIN_ARGS:
        sys.exit("usage: python -m plyforge_worker.pin CPUS COMMAND [ARGS...]")
    if sys.platform != "linux":
        sys.exit("plyforge_worker.pin runs on Linux only")
    cpus, command = argv[0], argv[1:]
    try:
        os.sched_setaffinity(0, parse_cpu_list(cpus))
        os.execvp(command[0], command)  # noqa: S606  # the worker's own command
    except (CpuListError, OSError) as error:
        print(f"plyforge_worker.pin: {error}", file=sys.stderr)
        sys.exit(CANNOT_RUN)


if __name__ == "__main__":
    main(sys.argv[1:])

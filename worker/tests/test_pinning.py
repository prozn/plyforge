"""Processes the worker starts on a CPU list run inside it, as do their children.

These start real processes on this machine. Linux only: on Windows the mask is set
through Win32 calls this suite can't run, and macOS can't pin.
"""

import os
import sys
import textwrap
from pathlib import Path

import pytest

from plyforge_worker.bench import bench_every_slot
from plyforge_worker.pinning import run_process

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="pins through sched_setaffinity"),
]

PRINT_AFFINITY = "import os; print(sorted(os.sched_getaffinity(0)))"


def allowed() -> list[int]:
    return sorted(os.sched_getaffinity(0)) if sys.platform == "linux" else []


async def test_a_process_started_on_cpus_runs_only_on_them() -> None:
    cpu = allowed()[-1]

    returncode, output = await run_process(
        [sys.executable, "-c", PRINT_AFFINITY], cpus=(cpu,), cwd=Path.cwd()
    )

    assert returncode == 0
    assert output.strip() == f"[{cpu}]"


async def test_its_children_inherit_the_mask() -> None:
    cpus = tuple(allowed()[:2])
    spawn_child = (
        f"import subprocess, sys; subprocess.run([sys.executable, '-c', {PRINT_AFFINITY!r}])"
    )

    _, output = await run_process([sys.executable, "-c", spawn_child], cpus=cpus, cwd=Path.cwd())

    assert output.strip() == str(sorted(cpus))


async def test_without_cpus_a_process_keeps_the_workers_mask() -> None:
    _, output = await run_process([sys.executable, "-c", PRINT_AFFINITY], cpus=None, cwd=Path.cwd())

    assert output.strip() == str(allowed())


def cpu_reporting_engine(directory: Path) -> Path:
    """A fake engine whose bench reports the one CPU it may run on as its node count."""
    engine = directory / "engine"
    engine.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable}
            import os
            (cpu,) = os.sched_getaffinity(0)
            print(f"Nodes searched : {{cpu}}")
            print("Nodes/second : 1000000")
        """)
    )
    engine.chmod(0o755)
    return engine


async def test_each_bench_copy_runs_on_its_slots_cpu(tmp_path: Path) -> None:
    engine = cpu_reporting_engine(tmp_path)
    cpus = tuple(reversed(allowed()[:2]))

    result = await bench_every_slot(engine, len(cpus), cpus)

    assert result.nodes == list(cpus)


async def test_more_bench_slots_than_cpus_share_them_in_turn(tmp_path: Path) -> None:
    engine = cpu_reporting_engine(tmp_path)
    cpus = tuple(allowed()[:2])

    result = await bench_every_slot(engine, len(cpus) + 1, cpus)

    assert result.nodes == [*cpus, cpus[0]]

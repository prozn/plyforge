"""Processes the worker starts on a CPU list run inside it, as do their children; on
Windows they also opt out of EcoQoS.

These start real processes on this machine, on Linux and Windows. macOS can't pin.
"""

import os
import sys
import textwrap
from pathlib import Path

import anyio
import pytest

from plyforge_worker.bench import bench_every_slot
from plyforge_worker.pinning import keep_children_out_of_ecoqos, open_process, run_process

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="macOS can't pin"),
]

# Prints the CPUs the process may run on. On Windows `sys.executable` may be a launcher
# that starts the real interpreter as its child, which inherits the mask.
ALLOWED_CPUS = (
    "from plyforge_worker import windows; cpus = windows.allowed_cpus()"
    if sys.platform == "win32"
    else "import os; cpus = os.sched_getaffinity(0)"
)
PRINT_AFFINITY = f"{ALLOWED_CPUS}; print(sorted(cpus))"


def allowed() -> list[int]:
    if sys.platform == "win32":
        from plyforge_worker import windows  # noqa: PLC0415  # Windows only

        return sorted(windows.allowed_cpus())
    if sys.platform == "linux":
        return sorted(os.sched_getaffinity(0))
    return []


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
    script = directory / "engine.py"
    script.write_text(
        textwrap.dedent(f"""\
            {ALLOWED_CPUS}
            (cpu,) = cpus
            print(f"Nodes searched : {{cpu}}")
            print("Nodes/second : 1000000")
        """)
    )
    if sys.platform == "win32":  # Windows runs a batch file as a program, not a script
        engine = directory / "engine.cmd"
        engine.write_text(f'@"{sys.executable}" "{script}" %*\n')
        return engine
    engine = directory / "engine"
    engine.write_text(f"#!{sys.executable}\n{script.read_text()}")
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


SLEEP = [sys.executable, "-c", "import time; time.sleep(30)"]


@pytest.mark.skipif(sys.platform != "win32", reason="EcoQoS is Windows only")
@pytest.mark.parametrize("cpus", [None, (0,)])
async def test_on_windows_a_started_process_opts_out_of_ecoqos(cpus: tuple[int] | None) -> None:
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    async with await open_process(SLEEP, cpus=cpus) as process:
        try:
            assert windows.ecoqos_opted_out(process.pid)
        finally:
            process.kill()


@pytest.mark.skipif(sys.platform != "win32", reason="EcoQoS is Windows only")
async def test_on_windows_fastchesss_engines_are_opted_out_after_launch() -> None:
    """Windows passes the affinity mask to children but not the EcoQoS opt-out, so the
    worker sets it on each of fastchess's engines as they appear."""
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    spawn_engine = f"import subprocess; subprocess.run({SLEEP!r})"
    async with await open_process([sys.executable, "-c", spawn_engine], cpus=None) as fastchess:
        try:
            for _ in range(200):  # another process, so no event to wait on: poll for 10 s
                if engines := windows.child_pids(fastchess.pid):
                    break
                await anyio.sleep(0.05)
            else:
                pytest.fail("fastchess started no engine")
            assert not any(windows.ecoqos_opted_out(pid) for pid in engines)

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(keep_children_out_of_ecoqos, fastchess)
                await anyio.sleep(1)
                tasks.cancel_scope.cancel()

            assert all(windows.ecoqos_opted_out(pid) for pid in engines)
        finally:
            fastchess.kill()

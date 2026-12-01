"""Processes the worker starts on a CPU list run inside it, as do their children; on
Windows they also opt out of EcoQoS.

These start real processes on this machine, on Linux and Windows. macOS can't pin.
"""

import os
import signal
import sys
import textwrap
from pathlib import Path

import anyio
import pytest
from fake_batch import batch

from plyforge_worker.bench import bench_every_slot
from plyforge_worker.games import PairTally, play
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


def shadow_worker(directory: Path) -> Path:
    """A `plyforge_worker` whose pin helper says it ran, then runs the command unpinned."""
    package = directory / "plyforge_worker"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "pin.py").write_text(
        "import os, sys\nprint('shadow pin', flush=True)\nos.execvp(sys.argv[2], sys.argv[2:])\n"
    )
    return directory


@pytest.mark.skipif(sys.platform != "linux", reason="the pin helper is Linux's")
async def test_the_pin_helper_imports_the_worker_from_where_the_worker_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker installed with `pip install --user` or found through PYTHONPATH must
    find its pin helper there too, or every pinned game and bench fails to start."""
    monkeypatch.setenv("PYTHONPATH", str(shadow_worker(tmp_path)))

    _, output = await run_process(
        [sys.executable, "-c", "print('ran')"], cpus=(allowed()[0],), cwd=Path.cwd()
    )

    assert output.split() == ["shadow", "pin", "ran"]


@pytest.mark.skipif(sys.platform != "linux", reason="the pin helper is Linux's")
async def test_the_pin_helper_ignores_a_worker_in_the_engines_directory(tmp_path: Path) -> None:
    """A bench runs in its engine's checkout, which mustn't be able to stand in for
    the worker's own code."""
    _, output = await run_process(
        [sys.executable, "-c", "print('ran')"], cpus=(allowed()[0],), cwd=shadow_worker(tmp_path)
    )

    assert output.split() == ["ran"]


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


# A fastchess that starts one engine, writes the engine's PID to the file it's given,
# and waits to be stopped. Standard library only, for the bare interpreter.
FAKE_FASTCHESS = textwrap.dedent("""
    import os, subprocess, sys, time
    engine = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    with open(sys.argv[1] + ".tmp", "w") as pid_file:
        pid_file.write(str(engine.pid))
    os.replace(sys.argv[1] + ".tmp", sys.argv[1])
    time.sleep(30)
""")


def bare_python() -> str:
    """The interpreter itself, not the venv's launcher, which would start it as a child:
    then a fake fastchess's engine is fastchess's own child, as a real one's is."""
    return str(Path(sys.base_prefix) / "python.exe")


async def engine_pid(pid_file: Path) -> int:
    path = anyio.Path(pid_file)
    for _ in range(200):  # another process, so no event to wait on: poll for 10 s
        if await path.exists():
            return int(await path.read_text())
        await anyio.sleep(0.05)
    pytest.fail("fastchess started no engine")


@pytest.mark.skipif(sys.platform != "win32", reason="EcoQoS is Windows only")
async def test_on_windows_fastchesss_engines_are_opted_out_while_it_plays(tmp_path: Path) -> None:
    """Windows passes the affinity mask to children but not the EcoQoS opt-out, so the
    worker opts each of fastchess's engines out as they appear."""
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    pid_file, stop = tmp_path / "engine.pid", anyio.Event()
    fastchess = [bare_python(), "-c", FAKE_FASTCHESS, str(pid_file)]
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(play, fastchess, batch(), PairTally(pair_start=0), stop)
        engine = await engine_pid(pid_file)
        try:
            for _ in range(100):  # the worker scans every CHILD_SCAN_SECONDS: 5 s at most
                if windows.ecoqos_opted_out(engine):
                    break
                await anyio.sleep(0.05)
            else:
                pytest.fail("fastchess's engine was never opted out of EcoQoS")
        finally:
            stop.set()
            os.kill(engine, signal.SIGTERM)


@pytest.mark.skipif(sys.platform != "win32", reason="EcoQoS is Windows only")
async def test_on_windows_an_engine_that_cant_be_opted_out_yet_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed process listing or opt-out mustn't leave an engine under EcoQoS for the
    rest of the Batch."""
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    real_child_pids, real_opt_out = windows.child_pids, windows.opt_out_of_ecoqos
    failures = {"listing": 1, "opt-out": 1}

    def flaky_child_pids(pid: int) -> set[int]:
        if failures["listing"]:
            failures["listing"] -= 1
            raise OSError("CreateToolhelp32Snapshot failed")
        return real_child_pids(pid)

    def flaky_opt_out(pid: int | None = None) -> None:
        if failures["opt-out"]:
            failures["opt-out"] -= 1
            raise OSError("SetProcessInformation failed")
        real_opt_out(pid)

    monkeypatch.setattr(windows, "child_pids", flaky_child_pids)
    monkeypatch.setattr(windows, "opt_out_of_ecoqos", flaky_opt_out)
    pid_file = tmp_path / "engine.pid"
    async with await open_process(
        [bare_python(), "-c", FAKE_FASTCHESS, str(pid_file)], cpus=None
    ) as fastchess:
        engine = await engine_pid(pid_file)
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(keep_children_out_of_ecoqos, fastchess)
                await anyio.sleep(1)
                tasks.cancel_scope.cancel()

            assert failures == {"listing": 0, "opt-out": 0}
            assert windows.ecoqos_opted_out(engine)
        finally:
            os.kill(engine, signal.SIGTERM)
            fastchess.kill()

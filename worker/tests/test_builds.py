"""Building an engine with this machine's real git and make."""

import contextlib
import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import anyio
import pytest

from plyforge_protocol import AcceptedCompiler, BuildSpec, Compiler, NetworkSpec
from plyforge_worker.builds import BuildError, EngineBuilds

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.native

# Names the binary as OpenBench expects, and as mudskipper's makefile does: `$(EXE)`,
# with `.exe` on Windows. The makefiles below write a script rather than compiling, so
# no compiler is needed.
OUT_PREAMBLE = """\
ifeq ($(OS),Windows_NT)
    OUT := $(EXE).exe
else
    OUT := $(EXE)
endif
"""

OPENBENCH_MAKEFILE = (
    OUT_PREAMBLE
    + """
default:
\tprintf 'engine\\n' > $(OUT)
"""
)


def _git(*args: str, cwd: Path) -> str:
    git = shutil.which("git")
    assert git is not None, "git is not on PATH"
    command = [git, "-c", "user.name=test", "-c", "user.email=test@example.com", *args]
    return subprocess.run(
        command, cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _engine_repo(root: Path, makefile: str, build_dir: str = ".") -> tuple[Path, str]:
    """A git repo with `makefile` in `build_dir`, and its commit."""
    (root / build_dir).mkdir(parents=True)
    (root / build_dir / "Makefile").write_text(makefile)
    _git("init", "--quiet", cwd=root)
    _git("add", ".", cwd=root)
    _git("commit", "--quiet", "-m", "engine", cwd=root)
    return root, _git("rev-parse", "HEAD", cwd=root)


async def test_the_binary_make_names_for_this_platform_is_built_and_then_reused(
    tmp_path: Path,
) -> None:
    """On Windows that is `<EXE>.exe`. Runs the real git and make: `just test-worker`
    includes it."""
    repo, sha = _engine_repo(tmp_path / "engine", OPENBENCH_MAKEFILE, "openbench/tune")
    spec = BuildSpec(
        engine="engine",
        repo_url=repo.as_uri(),
        ref="main",
        sha=sha,
        build_dir="openbench/tune",
        compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
    )
    home = tmp_path / "worker"

    binary = await EngineBuilds(home).build(spec, "gcc 15.2.0", {}, {})

    suffix = ".exe" if sys.platform == "win32" else ""
    assert binary.name == f"engine-{sha[:12]}{suffix}"
    assert binary.read_text() == "engine\n"

    # Out of reach, so that only the built binary can answer the second call.
    repo.rename(tmp_path / "gone")
    (home / "repos").rename(tmp_path / "gone-repos")
    assert await EngineBuilds(home).build(spec, "gcc 15.2.0", {}, {}) == binary


def _plain_spec(repo: Path, sha: str) -> BuildSpec:
    """The engine in `repo` at `sha`, built by make's default target at its root."""
    return BuildSpec(
        engine="engine",
        repo_url=repo.as_uri(),
        ref="main",
        sha=sha,
        build_dir=".",
        compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
    )


# Adds a line to the file `RUNS` names for each time make runs, then writes the binary.
COUNTING_MAKEFILE = (
    OUT_PREAMBLE
    + """
default:
\tprintf 'make\\n' >> '$(RUNS)'
\tprintf 'engine\\n' > $(OUT)
"""
)


async def test_the_same_build_asked_for_twice_at_once_runs_make_once(tmp_path: Path) -> None:
    """As two Lanes starting the same test do: both wait for the one build."""
    repo, sha = _engine_repo(tmp_path / "engine", COUNTING_MAKEFILE)
    spec = _plain_spec(repo, sha)
    runs = tmp_path / "runs"
    builds = EngineBuilds(tmp_path / "worker")
    binaries: list[Path] = []

    async def build() -> None:
        binaries.append(await builds.build(spec, "gcc 15.2.0", {"RUNS": str(runs)}, {}))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(build)
        tasks.start_soon(build)

    assert runs.read_text() == "make\n"
    first, second = binaries
    assert first == second
    assert first.read_text() == "engine\n"


# Adds a line to the file `RUNS` names, then fails.
FAILING_MAKEFILE = """\
default:
\tprintf 'make\\n' >> '$(RUNS)'
\tfalse
"""


async def test_a_build_that_fails_while_another_waits_for_it_fails_both(tmp_path: Path) -> None:
    """The waiting Lane gets the same BuildError rather than running make again. The
    failed build leaves nothing behind, not even git's read-only files on Windows."""
    repo, sha = _engine_repo(tmp_path / "engine", FAILING_MAKEFILE)
    spec = _plain_spec(repo, sha)
    runs = tmp_path / "runs"
    builds = EngineBuilds(tmp_path / "worker")
    errors: list[str] = []

    async def build() -> None:
        try:
            await builds.build(spec, "gcc 15.2.0", {"RUNS": str(runs)}, {})
        except BuildError as error:
            errors.append(str(error))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(build)
        tasks.start_soon(build)

    assert runs.read_text() == "make\n"
    assert errors == ["make -j exited with 2"] * 2
    assert list((tmp_path / "worker" / "builds").iterdir()) == []


# Says it started into the pipe `STARTED` names, then writes the binary once the file
# `GO` names exists.
WAITING_MAKEFILE = (
    OUT_PREAMBLE
    + """
default:
\tprintf 'make\\n' > '$(STARTED)'
\twhile [ ! -e '$(GO)' ]; do sleep 0.01; done
\tprintf 'engine\\n' > $(OUT)
"""
)


async def _started(pipe: Path) -> None:
    """Wait until a make writes to `pipe` that it started."""
    await anyio.to_thread.run_sync(pipe.read_text, abandon_on_cancel=True)


def _release(pipe: Path) -> None:
    """Let a wait on `pipe` that a failed test left behind end, so the test run can."""
    with contextlib.suppress(OSError):  # no one waits
        os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes for make to write")
async def test_a_build_cancelled_while_another_waits_for_it_is_built_by_the_other(
    tmp_path: Path,
) -> None:
    """As when the worker stops one Lane mid-build: the waiting Lane builds it itself."""
    repo, sha = _engine_repo(tmp_path / "engine", WAITING_MAKEFILE)
    spec = _plain_spec(repo, sha)
    started, go = tmp_path / "started", tmp_path / "go"
    os.mkfifo(started)
    make_vars = {"STARTED": str(started), "GO": str(go)}
    builds = EngineBuilds(tmp_path / "worker")
    first = anyio.CancelScope()
    binaries: list[Path] = []

    async def build_first() -> None:
        with first:
            await builds.build(spec, "gcc 15.2.0", make_vars, {})

    async def build_second() -> None:
        binaries.append(await builds.build(spec, "gcc 15.2.0", make_vars, {}))

    try:
        with anyio.fail_after(30):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(build_first)
                await _started(started)
                tasks.start_soon(build_second)
                await anyio.wait_all_tasks_blocked()  # the second waits for the first's make
                first.cancel()
                go.touch()
                await _started(started)
    finally:
        _release(started)

    assert first.cancelled_caught
    (binary,) = binaries
    assert binary.read_text() == "engine\n"


# Keeps writing files, as the compilers under make do, until its directory is gone or the
# file `STOP` names exists. Makes the file `STARTED` names once it has written some.
WRITING_MAKEFILE = """\
default:
\t@i=0; while [ ! -e '$(STOP)' ] && printf 'x' > "object-$$i"; do \\
\t\ti=$$((i + 1)); [ $$i -ne 100 ] || printf 'make\\n' > '$(STARTED)'; \\
\tdone
"""


async def test_a_build_cancelled_while_make_runs_leaves_nothing_behind(tmp_path: Path) -> None:
    """Not even what the processes make started write while the build is cleared away.
    Each scratch directory left would be a checkout and build tree."""
    repo, sha = _engine_repo(tmp_path / "engine", WRITING_MAKEFILE)
    started, stop = tmp_path / "started", tmp_path / "stop"
    make_vars = {"STARTED": str(started), "STOP": str(stop)}
    home = tmp_path / "worker"

    try:
        with anyio.fail_after(30):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(
                    EngineBuilds(home).build, _plain_spec(repo, sha), "gcc 15.2.0", make_vars, {}
                )
                while not started.exists():  # noqa: ASYNC110  # another process makes it
                    await anyio.sleep(0.01)
                tasks.cancel_scope.cancel()
        assert list((home / "builds").iterdir()) == []
    finally:
        stop.touch()  # ends a writer that a failed test left behind


# Reads its input to the end before it writes the binary, as a tool that prompts does.
READING_MAKEFILE = (
    OUT_PREAMBLE
    + """
default:
\tcat
\tprintf 'engine\\n' > $(OUT)
"""
)


async def test_a_make_that_reads_its_input_finds_none_rather_than_waiting(tmp_path: Path) -> None:
    repo, sha = _engine_repo(tmp_path / "engine", READING_MAKEFILE)

    with anyio.fail_after(10):
        binary = await EngineBuilds(tmp_path / "worker").build(
            _plain_spec(repo, sha), "gcc 15.2.0", {}, {}
        )

    assert binary.read_text() == "engine\n"


# Leaves a read-only directory behind, as Windows has them, and fails.
READ_ONLY_DIRECTORY_MAKEFILE = """\
default:
\tmkdir locked
\tattrib +R locked
\tfalse
"""


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has read-only directories")
async def test_on_windows_a_read_only_directory_is_cleared_away_too(tmp_path: Path) -> None:
    repo, sha = _engine_repo(tmp_path / "engine", READ_ONLY_DIRECTORY_MAKEFILE)
    home = tmp_path / "worker"

    with pytest.raises(BuildError, match="make -j exited with 2"):
        await EngineBuilds(home).build(_plain_spec(repo, sha), "gcc 15.2.0", {}, {})

    assert list((home / "builds").iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows starts make suspended")
async def test_on_windows_a_make_that_cannot_be_resumed_is_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever stopped it, such as Ctrl-C: waiting for it to end would take for ever."""
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    def interrupted(_pid: int, _cpus: object) -> None:
        raise RuntimeError("interrupted")

    monkeypatch.setattr(windows, "start_suspended", interrupted)
    repo, sha = _engine_repo(tmp_path / "engine", OPENBENCH_MAKEFILE)
    home = tmp_path / "worker"

    with anyio.fail_after(10), pytest.raises(RuntimeError, match="interrupted"):
        await EngineBuilds(home).build(_plain_spec(repo, sha), "gcc 15.2.0", {}, {})

    assert list((home / "builds").iterdir()) == []


async def test_two_commits_of_one_repo_build_at_once(tmp_path: Path) -> None:
    """As Dev and Base of one Engine do on two Lanes: they take turns at its mirror."""
    repo, first = _engine_repo(tmp_path / "engine", OPENBENCH_MAKEFILE)
    _git("commit", "--quiet", "--allow-empty", "-m", "again", cwd=repo)
    second = _git("rev-parse", "HEAD", cwd=repo)

    builds = EngineBuilds(tmp_path / "worker")
    binaries: dict[str, Path] = {}

    async def build(sha: str) -> None:
        binaries[sha] = await builds.build(_plain_spec(repo, sha), "gcc 15.2.0", {}, {})

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(build, first)
        tasks.start_soon(build, second)

    assert binaries[first] != binaries[second]
    assert binaries[first].read_text() == binaries[second].read_text() == "engine\n"


# Writes the Network path make was given into the "binary", so the test can see it.
NETWORK_MAKEFILE = (
    OUT_PREAMBLE
    + """
default:
\tprintf '%s\\n' '$(EVALFILE)' > $(OUT)
"""
)


async def test_a_binary_is_built_with_its_network_and_cached_apart_by_its_hash(
    tmp_path: Path,
) -> None:
    """The make variables also set the variable, as a snapshot taken before the API
    refused that may: the worker's value comes last, so it wins."""
    root, sha = _engine_repo(tmp_path / "engine", NETWORK_MAKEFILE)
    networks = tmp_path / "files"
    networks.mkdir()
    first, second = networks / ("a" * 64), networks / ("b" * 64)
    files = {path.name: path for path in (first, second)}

    def spec(network: Path) -> BuildSpec:
        return BuildSpec(
            engine="engine",
            repo_url=root.as_uri(),
            ref="main",
            sha=sha,
            build_dir=".",
            make_variables=["EVALFILE=stale.nnue"],
            compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
            network=NetworkSpec(sha256=network.name, make_variable="EVALFILE"),
        )

    home = tmp_path / "worker"

    one = await EngineBuilds(home).build(spec(first), "gcc 15.2.0", {}, files)
    two = await EngineBuilds(home).build(spec(second), "gcc 15.2.0", {}, files)
    root.rename(tmp_path / "gone")
    (home / "repos").rename(tmp_path / "gone-repos")
    again = await EngineBuilds(home).build(spec(first), "gcc 15.2.0", {}, files)

    assert one.read_text() == f"{first}\n"
    assert two.read_text() == f"{second}\n"
    assert again == one


# Its default target fails, so only the targets named build. `build` writes the targets
# make was given, in order, and a make variable into the "binary"; `strip` writes none.
TARGETS_MAKEFILE = (
    OUT_PREAMBLE
    + """
default:
\tfalse

build:
\tprintf '%s %s\\n' '$(MAKECMDGOALS)' '$(TUNE)' > $(OUT)

strip:
\t@true
"""
)


async def test_the_profiles_make_targets_are_built_in_order_and_cached_apart(
    tmp_path: Path,
) -> None:
    """A target that doesn't write the binary named by EXE is a build error."""
    root, sha = _engine_repo(tmp_path / "engine", TARGETS_MAKEFILE)

    def spec(*targets: str) -> BuildSpec:
        return BuildSpec(
            engine="engine",
            repo_url=root.as_uri(),
            ref="main",
            sha=sha,
            build_dir=".",
            make_targets=list(targets),
            make_variables=["TUNE=1"],
            compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
        )

    home = tmp_path / "worker"

    both = await EngineBuilds(home).build(spec("build", "strip"), "gcc 15.2.0", {}, {})
    one = await EngineBuilds(home).build(spec("build"), "gcc 15.2.0", {}, {})
    with pytest.raises(BuildError, match="did not produce"):
        await EngineBuilds(home).build(spec("strip"), "gcc 15.2.0", {}, {})

    assert both.read_text() == "build strip 1\n"
    assert one.read_text() == "build 1\n"


async def test_targets_that_spell_out_a_network_do_not_share_its_binary(tmp_path: Path) -> None:
    """The cache key marks where the targets end: without the mark, targets
    `EVALFILE <hash>` would give the key of a build with that Network, and be served
    its binary rather than run make, which has no such targets."""
    root, sha = _engine_repo(tmp_path / "engine", NETWORK_MAKEFILE)
    network = tmp_path / "files" / ("a" * 64)
    network.parent.mkdir()
    network.write_bytes(b"weights")
    home = tmp_path / "worker"

    def spec(targets: list[str], network_spec: NetworkSpec | None) -> BuildSpec:
        return BuildSpec(
            engine="engine",
            repo_url=root.as_uri(),
            ref="main",
            sha=sha,
            build_dir=".",
            make_targets=targets,
            compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
            network=network_spec,
        )

    with_network = spec([], NetworkSpec(sha256=network.name, make_variable="EVALFILE"))
    await EngineBuilds(home).build(with_network, "gcc 15.2.0", {}, {network.name: network})

    with pytest.raises(BuildError):
        await EngineBuilds(home).build(spec(["EVALFILE", network.name], None), "gcc 15.2.0", {}, {})


# Stands in for make: writes its arguments, one per line, into the binary named by EXE.
FAKE_MAKE = """\
#!/bin/sh
for argument in "$@"; do
    case "$argument" in EXE=*) exe="${argument#EXE=}" ;; esac
done
printf '%s\\n' "$@" > "$exe"
"""


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows runs only a make.exe as `make`, and the fake make is a shell script",
)
async def test_make_gets_its_flags_then_the_targets_then_the_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker's own variables and the Network's come after the profile's, so they
    win."""
    root, sha = _engine_repo(tmp_path / "engine", OPENBENCH_MAKEFILE)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "make").write_text(FAKE_MAKE)
    (tools / "make").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    network = tmp_path / "files" / ("a" * 64)
    network.parent.mkdir()
    network.write_bytes(b"weights")
    spec = BuildSpec(
        engine="engine",
        repo_url=root.as_uri(),
        ref="main",
        sha=sha,
        build_dir=".",
        make_targets=["profile-build", "strip"],
        make_variables=["TUNE=1"],
        compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
        network=NetworkSpec(sha256=network.name, make_variable="EVALFILE"),
    )

    binary = await EngineBuilds(tmp_path / "worker").build(
        spec, "gcc 15.2.0", {"CC": "gcc"}, {network.name: network}
    )

    assert binary.read_text().splitlines() == [
        "-j",
        "profile-build",
        "strip",
        f"EXE=engine-{sha[:12]}",
        "TUNE=1",
        "CC=gcc",
        f"EVALFILE={network.resolve()}",
    ]


# Stands in for git: a mirror clone makes its directory and dies, as a clone killed
# part way does; anything else goes to the real git.
FAKE_GIT_DYING_MIRROR = """\
#!/bin/sh
case " $* " in *" --mirror "*)
    for argument in "$@"; do target="$argument"; done
    mkdir -p "$target/objects"
    exit 1 ;;
esac
exec '{git}' "$@"
"""


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows runs only a git.exe as `git`, and the fake git is a shell script",
)
async def test_a_mirror_clone_that_dies_part_way_leaves_no_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise every later build would fetch into the broken mirror and fail."""
    repo, sha = _engine_repo(tmp_path / "engine", OPENBENCH_MAKEFILE)
    git = shutil.which("git")
    assert git is not None, "git is not on PATH"
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").write_text(FAKE_GIT_DYING_MIRROR.format(git=git))
    (tools / "git").chmod(0o755)
    real_path = os.environ["PATH"]
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{real_path}")
    builds = EngineBuilds(tmp_path / "worker")

    with pytest.raises(BuildError, match="git clone exited with 1"):
        await builds.build(_plain_spec(repo, sha), "gcc 15.2.0", {}, {})
    monkeypatch.setenv("PATH", real_path)
    binary = await builds.build(_plain_spec(repo, sha), "gcc 15.2.0", {}, {})

    assert binary.read_text() == "engine\n"

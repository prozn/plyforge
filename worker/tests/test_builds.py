"""Building an engine with this machine's real git and make."""

import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from plyforge_protocol import AcceptedCompiler, BuildSpec, Compiler, NetworkSpec
from plyforge_worker.builds import BuildError, build_engine

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.anyio, pytest.mark.native]

# Names the binary as OpenBench expects, and as mudskipper's makefile does: `$(EXE)`,
# with `.exe` on Windows. It writes a script rather than compiling, so no compiler is
# needed.
OPENBENCH_MAKEFILE = """\
ifeq ($(OS),Windows_NT)
    OUT := $(EXE).exe
else
    OUT := $(EXE)
endif

default:
\tprintf 'engine\\n' > $(OUT)
"""


def _git(*args: str, cwd: Path) -> str:
    git = shutil.which("git")
    assert git is not None, "git is not on PATH"
    command = [git, "-c", "user.name=test", "-c", "user.email=test@example.com", *args]
    return subprocess.run(
        command, cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _engine_repo(root: Path) -> tuple[Path, str]:
    """A git repo with an OpenBench makefile in `openbench/tune`, and its commit."""
    (root / "openbench" / "tune").mkdir(parents=True)
    (root / "openbench" / "tune" / "Makefile").write_text(OPENBENCH_MAKEFILE)
    _git("init", "--quiet", cwd=root)
    _git("add", ".", cwd=root)
    _git("commit", "--quiet", "-m", "engine", cwd=root)
    return root, _git("rev-parse", "HEAD", cwd=root)


async def test_the_binary_make_names_for_this_platform_is_built_and_then_reused(
    tmp_path: Path,
) -> None:
    """On Windows that is `<EXE>.exe`. Runs the real git and make: `just test-worker`
    includes it."""
    repo, sha = _engine_repo(tmp_path / "engine")
    spec = BuildSpec(
        engine="engine",
        repo_url=repo.as_uri(),
        ref="main",
        sha=sha,
        build_dir="openbench/tune",
        compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
    )
    home = tmp_path / "worker"

    binary = await build_engine(spec, home, "gcc 15.2.0", {}, {})

    suffix = ".exe" if sys.platform == "win32" else ""
    assert binary.name == f"engine-{sha[:12]}{suffix}"
    assert binary.read_text() == "engine\n"

    # Out of reach, so that only the built binary can answer the second call.
    repo.rename(tmp_path / "gone")
    (home / "repos").rename(tmp_path / "gone-repos")
    assert await build_engine(spec, home, "gcc 15.2.0", {}, {}) == binary


# Writes the Network path make was given into the "binary", so the test can see it.
NETWORK_MAKEFILE = """\
ifeq ($(OS),Windows_NT)
    OUT := $(EXE).exe
else
    OUT := $(EXE)
endif

default:
\tprintf '%s\\n' '$(EVALFILE)' > $(OUT)
"""


async def test_a_binary_is_built_with_its_network_and_cached_apart_by_its_hash(
    tmp_path: Path,
) -> None:
    """The make variables also set the variable, as a snapshot taken before the API
    refused that may: the worker's value comes last, so it wins."""
    root = tmp_path / "engine"
    root.mkdir()
    (root / "Makefile").write_text(NETWORK_MAKEFILE)
    _git("init", "--quiet", cwd=root)
    _git("add", ".", cwd=root)
    _git("commit", "--quiet", "-m", "engine", cwd=root)
    sha = _git("rev-parse", "HEAD", cwd=root)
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

    one = await build_engine(spec(first), home, "gcc 15.2.0", {}, files)
    two = await build_engine(spec(second), home, "gcc 15.2.0", {}, files)
    root.rename(tmp_path / "gone")
    (home / "repos").rename(tmp_path / "gone-repos")
    again = await build_engine(spec(first), home, "gcc 15.2.0", {}, files)

    assert one.read_text() == f"{first}\n"
    assert two.read_text() == f"{second}\n"
    assert again == one


# Its default target fails, so only the targets named build. `build` writes the targets
# make was given, in order, and a make variable into the "binary"; `strip` writes none.
TARGETS_MAKEFILE = """\
ifeq ($(OS),Windows_NT)
    OUT := $(EXE).exe
else
    OUT := $(EXE)
endif

default:
\tfalse

build:
\tprintf '%s %s\\n' '$(MAKECMDGOALS)' '$(TUNE)' > $(OUT)

strip:
\t@true
"""


async def test_the_profiles_make_targets_are_built_in_order_and_cached_apart(
    tmp_path: Path,
) -> None:
    """A target that doesn't write the binary named by EXE is a build error."""
    root = tmp_path / "engine"
    root.mkdir()
    (root / "Makefile").write_text(TARGETS_MAKEFILE)
    _git("init", "--quiet", cwd=root)
    _git("add", ".", cwd=root)
    _git("commit", "--quiet", "-m", "engine", cwd=root)
    sha = _git("rev-parse", "HEAD", cwd=root)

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

    both = await build_engine(spec("build", "strip"), home, "gcc 15.2.0", {}, {})
    one = await build_engine(spec("build"), home, "gcc 15.2.0", {}, {})
    with pytest.raises(BuildError, match="did not produce"):
        await build_engine(spec("strip"), home, "gcc 15.2.0", {}, {})

    assert both.read_text() == "build strip 1\n"
    assert one.read_text() == "build 1\n"

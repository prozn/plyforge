"""Building an engine with this machine's real git and make."""

import os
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

    binary = await build_engine(spec, home, "gcc 15.2.0", {}, {})

    suffix = ".exe" if sys.platform == "win32" else ""
    assert binary.name == f"engine-{sha[:12]}{suffix}"
    assert binary.read_text() == "engine\n"

    # Out of reach, so that only the built binary can answer the second call.
    repo.rename(tmp_path / "gone")
    (home / "repos").rename(tmp_path / "gone-repos")
    assert await build_engine(spec, home, "gcc 15.2.0", {}, {}) == binary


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

    both = await build_engine(spec("build", "strip"), home, "gcc 15.2.0", {}, {})
    one = await build_engine(spec("build"), home, "gcc 15.2.0", {}, {})
    with pytest.raises(BuildError, match="did not produce"):
        await build_engine(spec("strip"), home, "gcc 15.2.0", {}, {})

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
    await build_engine(with_network, home, "gcc 15.2.0", {}, {network.name: network})

    with pytest.raises(BuildError):
        await build_engine(spec(["EVALFILE", network.name], None), home, "gcc 15.2.0", {}, {})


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

    binary = await build_engine(
        spec, tmp_path / "worker", "gcc 15.2.0", {"CC": "gcc"}, {network.name: network}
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

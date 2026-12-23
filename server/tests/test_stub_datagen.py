"""The stub engine's `datagen`, which tests use in place of a real engine's: it follows
the datagen command contract (ADR 0007), run as the Engine's command template says.
"""

import io
import shlex
import subprocess
from typing import TYPE_CHECKING

import pytest
from stub_engine import BUILD_DIR, DATAGEN_ARGS, DATAGEN_COMMAND, DATAGEN_ERROR

from plyforge import viriformat
from plyforge_protocol import AcceptedCompiler, BuildSpec, Compiler
from plyforge_worker.builds import EngineBuilds

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A worker's home these tests share, so each commit is compiled once."""
    return tmp_path_factory.mktemp("home")


async def build(repo: StubEngineRepo, home: Path, ref: str = "HEAD") -> Path:
    spec = BuildSpec(
        engine="stub",
        repo_url=repo.url,
        ref=ref,
        sha=repo.sha(ref),
        build_dir=BUILD_DIR,
        compilers=[AcceptedCompiler(compiler=Compiler.GCC)],
    )
    return await EngineBuilds(home).build(spec, "cc", {}, {})


def run(*command: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # the stub engine this test built
        command, capture_output=True, text=True, check=False, timeout=10
    )


def datagen(
    exe: Path, out: Path, *, games: int | str, seed: int | str
) -> subprocess.CompletedProcess[str]:
    """Run the stub engine's command template with its placeholders filled in."""
    values = {"exe": exe, "games": games, "out": out, "seed": seed}
    command: list[str] = []
    for word in shlex.split(DATAGEN_COMMAND):
        command += shlex.split(DATAGEN_ARGS) if word == "{extra}" else [word.format(**values)]
    return run(*command)


async def test_datagen_writes_the_games_asked_for(
    stub_engine: StubEngineRepo, home: Path, tmp_path: Path
) -> None:
    exe = await build(stub_engine, home)
    out = tmp_path / "chunk.vf"

    result = datagen(exe, out, games=250, seed=7)

    assert (result.returncode, result.stderr) == (0, "")
    counts = viriformat.count(io.BytesIO(out.read_bytes()))
    assert counts.games == 250
    assert counts.positions > counts.games


async def test_datagen_output_depends_only_on_the_seed_and_number_of_games(
    stub_engine: StubEngineRepo, home: Path, tmp_path: Path
) -> None:
    exe = await build(stub_engine, home)

    def output(name: str, *, games: int = 5, seed: int) -> bytes:
        out = tmp_path / name
        assert datagen(exe, out, games=games, seed=seed).returncode == 0
        return out.read_bytes()

    # The largest seed there is, and its neighbour.
    first = output("first.vf", seed=2**64 - 1)
    other = output("other.vf", seed=2**64 - 2)

    assert output("again.vf", seed=2**64 - 1) == first
    assert other != first
    # A Chunk played again over its old file replaces it.
    assert output("other.vf", seed=2**64 - 1) == first


async def test_datagen_refuses_arguments_outside_the_contract(
    stub_engine: StubEngineRepo, home: Path, tmp_path: Path
) -> None:
    exe = await build(stub_engine, home)
    out = tmp_path / "chunk.vf"

    for games, seed in ((0, 7), ("many", 7), (5, -1), (5, 2**64)):
        result = datagen(exe, out, games=games, seed=seed)

        assert result.returncode != 0
        assert "usage: datagen" in result.stderr
        assert not out.exists()


async def test_a_commit_can_break_datagen_alone(
    stub_engine: StubEngineRepo, home: Path, tmp_path: Path
) -> None:
    stub_engine.commit(bench=1, message="Exits", branch="exits", breaks="datagen")
    stub_engine.commit(bench=2, message="No file", branch="no-file", breaks="datagen file")
    exits = await build(stub_engine, home, "exits")
    no_file = await build(stub_engine, home, "no-file")
    out = tmp_path / "chunk.vf"

    failed = datagen(exits, out, games=5, seed=7)
    assert failed.returncode == 1
    assert DATAGEN_ERROR in failed.stderr
    assert not out.exists()

    silent = datagen(no_file, out, games=5, seed=7)
    assert (silent.returncode, silent.stderr) == (0, "")
    assert not out.exists()

    for exe, bench in ((exits, 1), (no_file, 2)):
        assert f"{bench} nodes" in run(exe, "bench").stdout

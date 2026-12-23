"""A bare git repo holding a stub C engine, standing in for an engine's git host.

The engine answers the UCI handshake, `bench` and `datagen`, builds with
`make EXE=<name>` in its `src/` directory, and each commit's message ends in a
`Bench: N` line. Tests clone it over `file://`; `just e2e` mounts one into the instance's container.

    uv run python tools/stub_engine.py /path/to/stub-engine.git
"""

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

SOURCES = Path(__file__).with_name("stub_engine")
BUILD_DIR = "src"
DEFAULT_BENCH = 1234567
# The compiler error of a commit made with `breaks="build"`.
BUILD_ERROR = "stub engine: this commit does not build"
# What `make` prints for a commit made with `breaks="binary"`, building nothing.
NO_BINARY = "stub engine: nothing to build here"
# What `make` prints, failing, for a commit made with `network=...` when the Network it
# expects doesn't arrive as it should.
WRONG_NETWORK = "stub engine: not the expected Network"
# The stub engine's datagen settings, as an Engine has them: its command template, and
# extra arguments, which it accepts and ignores (but for `--hold`, in `engine.c`).
DATAGEN_COMMAND = "{exe} datagen 1 {games} {out} --seed {seed} {extra}"
DATAGEN_ARGS = "--soft-nodes 5000"
# What `datagen` prints, failing, for a commit made with `breaks="datagen"`.
DATAGEN_ERROR = "stub engine: datagen fails at this commit"

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Stub Author",
    "GIT_AUTHOR_EMAIL": "stub@plyforge.invalid",
    "GIT_COMMITTER_NAME": "Stub Author",
    "GIT_COMMITTER_EMAIL": "stub@plyforge.invalid",
    # One date for every commit, so the same commits make the same SHAs in every repo,
    # and a worker's build of a Revision serves every test that commits it.
    "GIT_AUTHOR_DATE": "2026-01-01T12:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T12:00:00Z",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(  # noqa: S603  # args are this module's own git commands
        ["git", *args],  # noqa: S607  # git from PATH, like every git call in Plyforge
        cwd=cwd,
        env={**os.environ, **_GIT_ENV},
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@dataclass
class StubEngineRepo:
    """A bare repo on disk, with a scratch clone beside it to commit through."""

    path: Path
    _work: Path

    @property
    def url(self) -> str:
        return self.path.as_uri()

    @classmethod
    def create(
        cls, path: Path, *, bench: int = DEFAULT_BENCH, branch: str = "main"
    ) -> StubEngineRepo:
        """Create the bare repo at `path` with one commit on `branch`."""
        path.mkdir(parents=True)
        _git("init", "--bare", f"--initial-branch={branch}", ".", cwd=path)
        work = path.with_name(f"{path.name}.work")
        work.mkdir()
        _git("clone", "--quiet", path.as_uri(), ".", cwd=work)
        _git("checkout", "--quiet", "-B", branch, cwd=work)
        source = work / BUILD_DIR
        source.mkdir()
        for name in ("engine.c", "Makefile"):
            (source / name).write_bytes((SOURCES / name).read_bytes())
        repo = cls(path=path, _work=work)
        repo.commit(bench=bench, message="Stub engine", branch=branch)
        return repo

    def copy(self, path: Path) -> StubEngineRepo:
        """A copy of this repo at `path`, with its own scratch clone: a few milliseconds
        where `create` runs git eight times."""
        work = path.with_name(f"{path.name}.work")
        shutil.copytree(self.path, path)
        shutil.copytree(self._work, work)
        config = work / ".git" / "config"
        config.write_text(
            config.read_text().replace(f"url = {self.url}\n", f"url = {path.as_uri()}\n")
        )
        return StubEngineRepo(path=path, _work=work)

    def commit(  # noqa: PLR0913  # one keyword option per way a commit's engine differs
        self,
        *,
        bench: int,
        message: str,
        branch: str = "main",
        bench_line: bool = True,
        breaks: Literal["bench", "build", "binary", "datagen", "datagen file"] | None = None,
        network: bytes | Literal["unset"] | None = None,
    ) -> str:
        """Commit a change of bench to `branch` (created from HEAD if new); returns its SHA.

        The message ends in a `Bench: N` line unless `bench_line` is False. `breaks`
        breaks the engine: with "bench", its `bench` prints nothing and exits with
        status 1; with "build", compiling it stops at an `#error` naming BUILD_ERROR;
        with "binary", `make` prints NO_BINARY and succeeds without building anything;
        with "datagen", its `datagen` prints DATAGEN_ERROR and exits with status 1; with
        "datagen file", its `datagen` exits with status 0 but writes no file.

        `network` makes `make` check `EVALFILE`: given bytes, it must be set on
        make's command line to a path, from `src/`, whose file holds those bytes; given
        "unset", it must not be set there at all. Otherwise make fails with
        WRONG_NETWORK."""
        _git("checkout", "--quiet", "-B", branch, cwd=self._work)
        header = f"#define BENCH {bench}\n"
        if breaks == "bench":
            header += "#define BENCH_CRASHES 1\n"
        elif breaks == "build":
            header += f"#error {BUILD_ERROR}\n"
        elif breaks == "datagen":
            header += f'#define DATAGEN_FAILS "{DATAGEN_ERROR}"\n'
        elif breaks == "datagen file":
            header += "#define DATAGEN_WRITES_NOTHING 1\n"
        (self._work / BUILD_DIR / "bench.h").write_text(header)
        makefile = (SOURCES / "Makefile").read_text()
        if breaks == "binary":
            makefile = f"$(EXE):\n\t@echo '{NO_BINARY}'\n"
        expected = self._work / BUILD_DIR / "expected.nnue"
        expected.unlink(missing_ok=True)
        if network is not None:
            makefile = _network_check(network) + makefile
        if isinstance(network, bytes):
            expected.write_bytes(network)
        (self._work / BUILD_DIR / "Makefile").write_text(makefile)
        _git("add", "--all", cwd=self._work)
        if bench_line:
            message += f"\n\nBench: {bench}"
        _git("commit", "--quiet", "-m", message, cwd=self._work)
        _git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", cwd=self._work)
        return self.sha(branch)

    def tag(self, name: str, ref: str = "HEAD") -> str:
        _git("tag", name, ref, cwd=self._work)
        _git("push", "--quiet", "origin", f"refs/tags/{name}", cwd=self._work)
        return self.sha(name)

    def sha(self, ref: str) -> str:
        return _git("rev-parse", f"{ref}^{{commit}}", cwd=self._work)


def _network_check(network: bytes | Literal["unset"]) -> str:
    """Makefile lines, ahead of the rest, that fail unless EVALFILE arrives as
    `StubEngineRepo.commit` says for `network`."""
    fail = f"$(error {WRONG_NETWORK}: EVALFILE=$(EVALFILE))"
    if network == "unset":
        return f"ifeq ($(origin EVALFILE),command line)\n{fail}\nendif\n"
    return (
        f"ifneq ($(origin EVALFILE),command line)\n{fail}\nendif\n"
        "ifneq ($(shell cmp -s '$(EVALFILE)' expected.nnue && echo same),same)\n"
        f"{fail}\nendif\n"
    )


if __name__ == "__main__":
    StubEngineRepo.create(Path(sys.argv[1]).resolve())

"""A bare git repo holding a stub C engine, standing in for an engine's git host.

The engine answers the UCI handshake and `bench`, builds with `make EXE=<name>` in
its `src/` directory, and each commit's message ends in a `Bench: N` line. Tests
clone it over `file://`; `just e2e` mounts one into the instance's container.

    uv run python tools/stub_engine.py /path/to/stub-engine.git
"""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SOURCES = Path(__file__).with_name("stub_engine")
BUILD_DIR = "src"
DEFAULT_BENCH = 1234567

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Stub Author",
    "GIT_AUTHOR_EMAIL": "stub@plyforge.invalid",
    "GIT_COMMITTER_NAME": "Stub Author",
    "GIT_COMMITTER_EMAIL": "stub@plyforge.invalid",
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

    def commit(
        self,
        *,
        bench: int,
        message: str,
        branch: str = "main",
        bench_line: bool = True,
        bench_crashes: bool = False,
    ) -> str:
        """Commit a change of bench to `branch` (created from HEAD if new); returns its SHA.

        The message ends in a `Bench: N` line unless `bench_line` is False. With
        `bench_crashes`, the engine's `bench` prints nothing and exits with status 1."""
        _git("checkout", "--quiet", "-B", branch, cwd=self._work)
        header = f"#define BENCH {bench}\n"
        if bench_crashes:
            header += "#define BENCH_CRASHES 1\n"
        (self._work / BUILD_DIR / "bench.h").write_text(header)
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


if __name__ == "__main__":
    StubEngineRepo.create(Path(sys.argv[1]).resolve())

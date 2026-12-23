"""Building an engine: clone or fetch its repo, check out the pinned commit, run `make`."""

import contextlib
import hashlib
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

from plyforge_protocol import credential_env, log_tail
from plyforge_worker.process_tree import run_process_tree

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from plyforge_protocol import BuildSpec

logger = logging.getLogger(__name__)

_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"}


class BuildError(Exception):
    """Cloning, checking out or compiling an engine failed. `log` is the output's tail."""

    def __init__(self, message: str, log: str) -> None:
        super().__init__(message)
        self.log = log


async def _run(
    command: list[str],
    cwd: Path | None = None,
    credential: str | None = None,
    *,
    whole_tree: bool = False,
) -> bytes:
    """Run `command` and return its output, git sending `credential` to the repo's host.
    With `whole_tree`, cancelling it ends what it started too, but it has no terminal,
    where git's ssh may ask for a passphrase. Raises BuildError if it can't be started,
    such as when `cwd` doesn't exist, or exits with an error."""
    env = {**os.environ, **_GIT_ENV, **credential_env(credential)}
    try:
        if whole_tree:
            result = await run_process_tree(command, cwd=cwd, env=env)
        else:
            result = await anyio.run_process(
                command, cwd=cwd, env=env, check=False, stderr=subprocess.STDOUT
            )
    except OSError as error:
        raise BuildError(f"{command[0]} {command[1]} could not start: {error}", "") from error
    if result.returncode != 0:
        raise BuildError(
            f"{command[0]} {command[1]} exited with {result.returncode}", log_tail(result.stdout)
        )
    return result.stdout


def binary_cache_dir(home: Path) -> Path:
    """Where built engines are kept in the worker's home, apart from the file cache."""
    return home / "builds"


def _binary_name(exe: str) -> str:
    """The file `make EXE=<exe>` produces. On Windows engines write `<exe>.exe`, as
    OpenBench expects, and MinGW's gcc adds the suffix to `-o <exe>` by itself."""
    return f"{exe}.exe" if sys.platform == "win32" else exe


# Ends the make targets in a binary-cache key. It is neither a target nor a `NAME=value`
# variable, so what follows can't pass for more targets.
_TARGETS_END = "\x01"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _unlock(remove: Callable[[str], None], path: str, _error: BaseException) -> None:
    """Carry on past what `shutil.rmtree` can't remove. Windows removes nothing
    read-only, as git's objects are, so there it is made writable and removed, unless it
    is a link: that would make its target writable."""
    if sys.platform == "win32" and remove in (os.unlink, os.rmdir) and not os.path.islink(path):
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IWRITE)
            remove(path)


async def _remove_tree(directory: Path) -> None:
    """Remove `directory`, if it is still there, even when the caller is cancelled. A
    process killed just before may still write to it or hold it open for a moment, so it
    is tried again for up to a second."""
    with anyio.CancelScope(shield=True):
        for _ in range(10):
            await anyio.to_thread.run_sync(lambda: shutil.rmtree(directory, onexc=_unlock))
            if not await anyio.Path(directory).exists():
                return
            await anyio.sleep(0.1)
    logger.warning("Can't remove %s", directory)


async def _clone_mirror(spec: BuildSpec, mirror: Path) -> None:
    """Clone the Engine's repo as a bare mirror at `mirror`. It is cloned beside it and
    moved there only once whole, so a clone that fails or is cut short leaves no mirror
    for later builds to fetch into."""
    await anyio.Path(mirror.parent).mkdir(parents=True, exist_ok=True)
    partial = Path(tempfile.mkdtemp(prefix=f"{mirror.name}.partial-", dir=mirror.parent))
    try:
        await _run(
            ["git", "clone", "--mirror", "--quiet", "--", spec.repo_url, str(partial)],
            credential=spec.credential,
        )
        await anyio.Path(partial).replace(mirror)
    finally:
        await _remove_tree(partial)


@dataclass(frozen=True)
class _Plan:
    """Where one build's binary goes, and the make variables it is built with."""

    exe: str
    compiler: str
    target: Path
    binary: Path
    variables: tuple[str, ...]


def _plan(
    spec: BuildSpec,
    home: Path,
    compiler: str,
    make_vars: Mapping[str, str],
    files: Mapping[str, Path],
) -> _Plan:
    exe = f"{spec.engine}-{spec.sha[:12]}"
    variables = [*spec.make_variables, *(f"{name}={value}" for name, value in make_vars.items())]
    # Targets are ended by a mark only when there are any, so a build with none keeps
    # the key it had before Build profiles had targets.
    targets = [*spec.make_targets, _TARGETS_END] if spec.make_targets else []
    key_parts = [spec.build_dir, compiler, *targets, *variables]
    if (network := spec.network) is not None:
        variables.append(f"{network.make_variable}={files[network.sha256].resolve()}")
        key_parts += [network.make_variable, network.sha256]
    key = "\0".join(key_parts)
    target = binary_cache_dir(home) / f"{exe}-{_digest(key)}"
    return _Plan(
        exe, compiler, target, target / spec.build_dir / _binary_name(exe), tuple(variables)
    )


@dataclass
class _UnderWay:
    """A build in progress, which others asking for the same build wait for."""

    done: anyio.Event = field(default_factory=anyio.Event)
    # Its binary, or why it failed; None if it ended any other way, such as cancelled.
    outcome: Path | BuildError | None = None


class EngineBuilds:
    """Engine builds under a worker's `home`, shared by its Lanes.

    A binary built before by the same compiler, with the same targets, variables and
    Network, is reused. A build asked for while the same one is under way waits for it,
    and gets its binary or its BuildError. Builds from one repo take turns at its mirror.
    """

    def __init__(self, home: Path) -> None:
        self._home = home
        self._under_way: dict[Path, _UnderWay] = {}
        self._mirrors: dict[Path, anyio.Lock] = {}

    async def build(
        self,
        spec: BuildSpec,
        compiler: str,
        make_vars: Mapping[str, str],
        files: Mapping[str, Path],
    ) -> Path:
        """Build `spec` with `compiler`, such as `gcc 15.2.0`, and return the binary.
        make builds the Build profile's make targets, or its default target when there
        are none, and must still write the binary named by `EXE`. `make_vars` go to
        make, such as `CC` and `CXX`, after the Build profile's own make variables.
        `files` are the Batch's files in the file cache, by SHA-256: when `spec` names a
        Network, make gets its variable set to the Network's absolute path, last, so it
        wins over a make variable that sets it too."""
        plan = _plan(spec, self._home, compiler, make_vars, files)
        while (other := self._under_way.get(plan.target)) is not None:
            await other.done.wait()
            if isinstance(other.outcome, BuildError):
                raise BuildError(str(other.outcome), other.outcome.log)
            if other.outcome is not None:
                return other.outcome
            # It ended without an outcome: build it here, unless another took it up first.
        if plan.binary.is_file():
            return plan.binary
        mine = self._under_way[plan.target] = _UnderWay()
        try:
            mine.outcome = await self._make(spec, plan)
        except BuildError as error:
            mine.outcome = error
            raise
        finally:
            del self._under_way[plan.target]
            mine.done.set()
        return mine.outcome

    async def _make(self, spec: BuildSpec, plan: _Plan) -> Path:
        plan.target.parent.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix=f"{plan.exe}-", dir=plan.target.parent))
        try:
            await self._clone(spec, scratch)
            await _run(["git", "-C", str(scratch), "checkout", "--quiet", "--detach", spec.sha])
            logger.info("Building %s at %s with %s", spec.engine, spec.sha[:12], plan.compiler)
            output = await _run(
                ["make", "-j", *spec.make_targets, f"EXE={plan.exe}", *plan.variables],
                cwd=scratch / spec.build_dir,
                whole_tree=True,
            )
            if not (scratch / spec.build_dir / plan.binary.name).is_file():
                raise BuildError(
                    f"make did not produce {plan.binary.name} in {spec.build_dir}",
                    log_tail(output),
                )
            await anyio.Path(scratch).replace(plan.target)
        finally:
            await _remove_tree(scratch)
        return plan.binary

    async def _clone(self, spec: BuildSpec, scratch: Path) -> None:
        """Clone the Engine's repo into `scratch`, with no checkout, from a bare mirror
        of it that holds `spec.sha`, fetched only when needed. Builds from one repo take
        turns at its mirror."""
        mirror = self._home / "repos" / f"{_digest(spec.repo_url)}.git"
        async with self._mirrors.setdefault(mirror, anyio.Lock()):
            if not mirror.exists():
                await _clone_mirror(spec, mirror)
            else:
                try:
                    await _run(
                        [
                            "git",
                            "--git-dir",
                            str(mirror),
                            "cat-file",
                            "-e",
                            f"{spec.sha}^{{commit}}",
                        ]
                    )
                except BuildError:
                    await _run(
                        ["git", "--git-dir", str(mirror), "fetch", "--prune", "--quiet", "origin"],
                        credential=spec.credential,
                    )
            await _run(["git", "clone", "--quiet", "--no-checkout", str(mirror), str(scratch)])

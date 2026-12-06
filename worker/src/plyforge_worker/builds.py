"""Building an engine: clone or fetch its repo, check out the pinned commit, run `make`."""

import hashlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

from plyforge_protocol import credential_env, log_tail

if TYPE_CHECKING:
    from collections.abc import Mapping

    from plyforge_protocol import BuildSpec

logger = logging.getLogger(__name__)

_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"}


class BuildError(Exception):
    """Cloning, checking out or compiling an engine failed. `log` is the output's tail."""

    def __init__(self, message: str, log: str) -> None:
        super().__init__(message)
        self.log = log


async def _run(command: list[str], cwd: Path | None = None, credential: str | None = None) -> bytes:
    """Run `command` and return its output, git sending `credential` to the repo's host.
    Raises BuildError if it can't be started, such as when `cwd` doesn't exist, or exits
    with an error."""
    env = {**os.environ, **_GIT_ENV, **credential_env(credential)}
    try:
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


# Marks where a binary-cache key's Network parts begin. It is neither a make target nor
# a `NAME=value` variable, so the Network's parts can't pass for either.
_NETWORK_MARK = "\x01"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


async def _mirror(spec: BuildSpec, repos: Path) -> Path:
    """A bare mirror of the Engine's repo holding `spec.sha`, fetched only when needed."""
    mirror = repos / f"{_digest(spec.repo_url)}.git"
    if not mirror.exists():
        await anyio.Path(repos).mkdir(parents=True, exist_ok=True)
        await _run(
            ["git", "clone", "--mirror", "--quiet", "--", spec.repo_url, str(mirror)],
            credential=spec.credential,
        )
    else:
        try:
            await _run(
                ["git", "--git-dir", str(mirror), "cat-file", "-e", f"{spec.sha}^{{commit}}"]
            )
        except BuildError:
            await _run(
                ["git", "--git-dir", str(mirror), "fetch", "--prune", "--quiet", "origin"],
                credential=spec.credential,
            )
    return mirror


async def build_engine(
    spec: BuildSpec,
    home: Path,
    compiler: str,
    make_vars: Mapping[str, str],
    files: Mapping[str, Path],
) -> Path:
    """Build `spec` with `compiler`, such as `gcc 15.2.0`, and return the binary.
    make builds the Build profile's make targets, or its default target when there are
    none, and must still write the binary named by `EXE`. `make_vars` go to make, such as
    `CC` and `CXX`, after the Build profile's own make variables. `files` are the Batch's
    files in the file cache, by SHA-256: when `spec` names a Network, make gets its
    variable set to the Network's absolute path, last, so it wins over a make variable
    that sets it too. A binary built before by the same compiler, with the same targets,
    variables and Network, is reused."""
    exe = f"{spec.engine}-{spec.sha[:12]}"
    variables = [*spec.make_variables, *(f"{name}={value}" for name, value in make_vars.items())]
    # A target never holds `=` and a variable always does, so neither can pass for the
    # other. A build with no targets and no Network keeps the key it had before Build
    # profiles had targets.
    key_parts = [spec.build_dir, compiler, *spec.make_targets, *variables]
    if (network := spec.network) is not None:
        variables.append(f"{network.make_variable}={files[network.sha256].resolve()}")
        key_parts += [_NETWORK_MARK, network.make_variable, network.sha256]
    key = "\0".join(key_parts)
    target = binary_cache_dir(home) / f"{exe}-{_digest(key)}"
    binary = target / spec.build_dir / _binary_name(exe)
    if binary.is_file():
        return binary
    mirror = await _mirror(spec, home / "repos")
    target.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=f"{exe}-", dir=target.parent))
    try:
        await _run(["git", "clone", "--quiet", "--no-checkout", str(mirror), str(scratch)])
        await _run(["git", "-C", str(scratch), "checkout", "--quiet", "--detach", spec.sha])
        logger.info("Building %s at %s with %s", spec.engine, spec.sha[:12], compiler)
        output = await _run(
            ["make", "-j", *spec.make_targets, f"EXE={exe}", *variables],
            cwd=scratch / spec.build_dir,
        )
        if not (scratch / spec.build_dir / binary.name).is_file():
            raise BuildError(
                f"make did not produce {binary.name} in {spec.build_dir}", log_tail(output)
            )
        await anyio.Path(scratch).replace(target)
    finally:
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(scratch, ignore_errors=True))
    return binary

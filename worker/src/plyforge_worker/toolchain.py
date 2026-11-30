"""Finding the compilers and tools on this machine, by running the protocol's probe table."""

import logging
import subprocess
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field

import anyio

from plyforge_protocol import COMPANIONS, PROBES, Compiler, CpuFlag, ToolProbe, in_list_order
from plyforge_protocol.toolchain import Identified, c_compiler_probe, major

logger = logging.getLogger(__name__)

# Runs a command and returns its output, or None when it can't be run or fails.
Runner = Callable[[Sequence[str]], Awaitable[str | None]]

_PROBE_TIMEOUT_SECONDS = 30.0


async def run_tool(command: Sequence[str]) -> str | None:
    """`command`'s output, with empty stdin; None if it isn't found, fails or hangs."""
    with anyio.move_on_after(_PROBE_TIMEOUT_SECONDS):
        try:
            result = await anyio.run_process(
                list(command), input=b"", check=False, stderr=subprocess.STDOUT
            )
        except OSError:
            return None
        if result.returncode != 0:
            return None
        return result.stdout.decode(errors="replace")
    return None


class ToolchainError(Exception):
    """The operator pinned a toolchain the probe can't use."""


@dataclass(frozen=True)
class FoundTool:
    name: str
    version: str
    # The make variables naming its executables, such as `CC` and `CXX`.
    make_vars: dict[str, str] = field(default_factory=dict)
    cpu_flags: frozenset[CpuFlag] = frozenset()


@dataclass(frozen=True)
class Toolchain:
    """The tools found, by name: `git`, `make`, and compilers by `Compiler`."""

    tools: dict[str, FoundTool]

    def versions(self) -> dict[str, str]:
        return {name: tool.version for name, tool in self.tools.items()}

    def cpu_flags(self) -> dict[Compiler, list[CpuFlag]]:
        """The CPU flags each compiler's `native` builds may use, by compiler."""
        compilers = {compiler.value: compiler for compiler in Compiler}
        return {
            compilers[name]: in_list_order(tool.cpu_flags)
            for name, tool in self.tools.items()
            if name in compilers and tool.cpu_flags
        }


async def _identify(probe: ToolProbe, run: Runner) -> Identified | None:
    """The tool every one of the probe's executables reports, and the first's version."""
    found: Identified | None = None
    for executable in probe.executables.values():
        output = await run([executable, *probe.version_args])
        parsed = None if output is None else probe.parse(output)
        if parsed is None or (found is not None and parsed.tool != found.tool):
            return None
        found = found or parsed
    return found


async def _has_companions(name: str, version: str, run: Runner) -> bool:
    for companion in COMPANIONS.get(name, ()):
        for command in companion.commands:
            args = [arg.replace("{major}", major(version)) for arg in command]
            output = await run(args)
            parsed = None if output is None else companion.parse(output)
            if parsed is not None and (
                not companion.same_major or major(parsed.version) == major(version)
            ):
                break
        else:
            logger.info("%s %s is left out: no matching %s", name, version, companion.name)
            return False
    return True


async def probe_toolchain(
    run: Runner = run_tool,
    *,
    cc: str | None = None,
    cxx: str | None = None,
    hidden: Collection[str] = (),
) -> Toolchain:
    """Run the probe table. `cc` and `cxx` pin a C compiler pair's paths, which then
    stand for whichever compiler they turn out to be; `hidden` names tools to leave out."""
    probes = list(PROBES)
    pinned = None
    if cc is not None and cxx is not None:
        pinned = c_compiler_probe("pinned", cc, cxx)
        probes.insert(0, pinned)
    tools: dict[str, FoundTool] = {}
    for probe in probes:
        identified = await _identify(probe, run)
        if identified is None and probe is pinned:
            raise ToolchainError(f"--cc {cc} and --cxx {cxx} aren't one gcc or clang pair.")
        if identified is None:
            continue
        name, version = identified
        if name in tools or name in hidden or not await _has_companions(name, version, run):
            continue
        flags: frozenset[CpuFlag] = frozenset()
        if probe.cpu_flag_args is not None and probe.cpu_flag_parse is not None:
            first = next(iter(probe.executables.values()))
            output = await run([first, *probe.cpu_flag_args])
            flags = frozenset() if output is None else probe.cpu_flag_parse(output)
        tools[name] = FoundTool(
            name=name,
            version=version,
            make_vars=dict(probe.executables) if probe.make_vars else {},
            cpu_flags=flags,
        )
    return Toolchain(tools)

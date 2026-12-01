"""Record this machine's CPU topology into `topology_outputs/`, for the probe tests.

    uv run just record-topology <name>

On Linux it writes the sysfs files the probe reads as `<name>.sysfs`, one
`path: contents` line per file, with paths relative to `/sys`, and the `/proc/cpuinfo`
fields it reads without CPU sysfs as `<name>.cpuinfo`. On Windows it writes
`GetLogicalProcessorInformationEx(RelationProcessorCore)`'s buffer as hex in
`<name>.hex`, and on macOS the `hw.*` sysctls the probe reads as `<name>.json`. Add what
the machine is to the list in `fake_topology.py`.
"""

import json
import sys
from pathlib import Path

from fake_topology import OUTPUTS

from plyforge_worker import cpus

_SYSFS = Path("/sys")


def _sysfs_lines() -> list[str]:
    paths: list[Path] = []
    cpu_root = _SYSFS / "devices/system/cpu"
    for cpu in sorted(cpu_root.iterdir(), key=lambda p: p.name):
        if cpus.cpu_number(cpu.name) is not None:
            paths += [cpu / f"topology/{name}" for name in cpus.SIBLING_FILES]
            paths.append(cpu / "cpu_capacity")
    paths += [_SYSFS / f"devices/{pmu}/cpus" for pmu, _ in cpus.HYBRID_PMUS]
    lines = []
    for path in paths:
        try:
            contents = path.read_text().strip()
        except OSError:
            continue
        lines.append(f"{path.relative_to(_SYSFS)}: {contents}")
    return lines


def _cpuinfo_text() -> str:
    """`/proc/cpuinfo` cut to the fields the probe reads, one block per CPU."""
    blocks = Path("/proc/cpuinfo").read_text().strip().split("\n\n")
    kept = [
        "\n".join(
            line for line in block.splitlines() if line.split(":")[0].strip() in cpus.CPUINFO_FIELDS
        )
        for block in blocks
    ]
    return "\n\n".join(kept) + "\n"


def _macos_sysctls() -> dict[str, int | str]:
    """Every sysctl the probe reads on this Mac, by running it."""
    read: dict[str, int | str] = {}

    def recording(name: str) -> int | str | None:
        value = cpus.sysctl(name)
        if value is not None:
            read[name] = value
        return value

    cpus.macos_topology(recording)
    return read


def record(name: str) -> list[Path]:
    if sys.platform == "linux":
        path = OUTPUTS / f"{name}.sysfs"
        path.write_text("\n".join(_sysfs_lines()) + "\n")
        cpuinfo = OUTPUTS / f"{name}.cpuinfo"
        cpuinfo.write_text(_cpuinfo_text())
        return [path, cpuinfo]
    if sys.platform == "win32":
        path = OUTPUTS / f"{name}.hex"
        from plyforge_worker import windows  # noqa: PLC0415  # Windows only

        path.write_text(windows.processor_cores().hex() + "\n")
        return [path]
    if sys.platform == "darwin":
        path = OUTPUTS / f"{name}.json"
        path.write_text(json.dumps(_macos_sysctls(), indent=2) + "\n")
        return [path]
    raise SystemExit(f"no topology probe for {sys.platform}")


if __name__ == "__main__":
    if len(sys.argv) != 2:  # noqa: PLR2004  # the script and a name
        raise SystemExit("usage: record_topology.py <name>")
    for path in record(sys.argv[1]):
        print(f"wrote {path}")

"""Record this machine's CPU topology into `topology_outputs/`, for the probe tests.

    uv run just record-topology <name>

On Linux it writes the sysfs files the probe reads as `<name>.sysfs`, one
`path: contents` line per file, with paths relative to `/sys`. On Windows it writes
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


def record(name: str) -> Path:
    if sys.platform == "linux":
        path = OUTPUTS / f"{name}.sysfs"
        path.write_text("\n".join(_sysfs_lines()) + "\n")
    elif sys.platform == "win32":
        path = OUTPUTS / f"{name}.hex"
        from plyforge_worker import windows  # noqa: PLC0415  # Windows only

        path.write_text(windows.processor_cores().hex() + "\n")
    elif sys.platform == "darwin":
        path = OUTPUTS / f"{name}.json"
        path.write_text(json.dumps(cpus.macos_sysctls(cpus.sysctl), indent=2) + "\n")
    else:
        raise SystemExit(f"no topology probe for {sys.platform}")
    return path


if __name__ == "__main__":
    if len(sys.argv) != 2:  # noqa: PLR2004  # the script and a name
        raise SystemExit("usage: record_topology.py <name>")
    print(f"wrote {record(sys.argv[1])}")

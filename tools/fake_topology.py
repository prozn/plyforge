"""Recorded CPU topologies for the worker's topology probe.

The files in `topology_outputs/` are real, recorded with `just record-topology` unless
noted, and each name says where it came from:

- `linux-x86_64-vm-4cpu.sysfs` and `.cpuinfo`: a 4-CPU x86-64 Linux VM on a Ryzen 9
  5900XT, no SMT visible, `cpu_capacity` 1024 everywhere.
- `linux-x86_64-4core-smt.cpuinfo`: written by hand, not recorded: `/proc/cpuinfo`
  for 4 cores with SMT, numbered as Intel does, so CPUs n and n+4 share core n.
- `linux-rk3588-arm64.cpuinfo`: written by hand, not recorded: ARM's `/proc/cpuinfo`
  has no `physical id` or `core id`, so only `processor` survives recording.
- `linux-i5-14600k-hybrid.sysfs`: written by hand, not recorded: an i5-14600K as
  fishtest#2450 reports it, `cpu_core` 0-11 (6 P-cores with HT) and `cpu_atom` 12-19,
  with `cpu_capacity` 1024 everywhere as the kernel leaves it on hybrid parts with SMT.
- `linux-rk3588-arm64.sysfs`: written by hand, not recorded: an RK3588, four
  Cortex-A55 at capacity 414 (CPUs 0-3) and four Cortex-A76 at 1024 (CPUs 4-7).
- `windows-i5-1235u-x86.hex`: built by hand, not recorded: the
  `RelationProcessorCore` records of an i5-1235U as fishtest#2450 reports them, as
  32-bit Python receives them, with 4-byte affinity masks: two P-cores with HT at
  efficiency class 1 (processors 0-3) and eight E-cores at class 0 (4-11).
- `windows-i9-13900k.hex`: an i9-13900K, 8 P-cores with HT at
  efficiency class 1 (processors 0-15) and 16 E-cores at class 0 (16-31).
- `macos-m2-pro-12core.json`: written by hand, not recorded: an M2 Pro with 8
  Performance and 4 Efficiency cores. A macOS VM can't record it: one on an M1 Pro
  sees a single perflevel, as below, so it needs a Mac running macOS directly.
- `macos-m1-pro-vm-10cpu.json`: a macOS 27 VM given all ten cores of an M1 Pro. The
  VM hides the host's 8 Performance and 2 Efficiency cores behind one perflevel named
  `Standard`, so the worker plays on all ten.

Replace the hand-written ones with recordings when such a machine is at hand.
"""

import json
from pathlib import Path

OUTPUTS = Path(__file__).with_name("topology_outputs")


def sysfs_tree(name: str, root: Path) -> Path:
    """Write a recorded `<name>.sysfs` out as files under `root`, which stands for `/sys`."""
    for line in (OUTPUTS / f"{name}.sysfs").read_text().splitlines():
        relative, _, contents = line.partition(": ")
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents + "\n")
    return root


def cpuinfo(name: str) -> Path:
    """A recorded machine's `/proc/cpuinfo` fields, as a file the probe can read."""
    return OUTPUTS / f"{name}.cpuinfo"


def windows_buffer(name: str) -> bytes:
    return bytes.fromhex((OUTPUTS / f"{name}.hex").read_text().strip())


def macos_sysctl(name: str) -> dict[str, int | str]:
    """A recorded machine's `hw.*` sysctls; look one up with `.get`."""
    return json.loads((OUTPUTS / f"{name}.json").read_text())

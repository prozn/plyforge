"""The machine's CPU topology, and which CPUs the worker plays on.

A Core class is a set of physical cores of one speed: P-cores and E-cores on a hybrid
CPU, or every core on a uniform one. The probe uses the standard library only: sysfs on
Linux, `GetLogicalProcessorInformationEx` through ctypes on Windows and `sysctlbyname`
on macOS. A topology it can't tell apart counts as one class.
"""

import ctypes
import enum
import os
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from plyforge_protocol import CoreClassUse, CoreLayout

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping

    Sysctl = Callable[[str], int | str | None]

# The files naming a CPU's SMT siblings, current name first.
SIBLING_FILES = ("core_cpus_list", "thread_siblings_list")
# Intel hybrid PMUs listing each Core class's CPUs, fastest first, with the class name.
HYBRID_PMUS = (("cpu_core", "P-cores"), ("cpu_atom", "E-cores"), ("cpu_lowpower", "LP E-cores"))

_CPU_LIST = re.compile(r"^\d+(-\d+)?(,\d+(-\d+)?)*$")
_CPU_DIR = re.compile(r"^cpu(\d+)$")


class CpuListError(ValueError):
    """Text that isn't a CPU list such as `0,2,4-7`."""


def parse_cpu_list(text: str) -> tuple[int, ...]:
    """The CPUs in a list such as `0,2,4-7`, in the order given, without repeats."""
    text = text.strip()
    if not _CPU_LIST.match(text):
        raise CpuListError(f"{text!r} is not a CPU list such as 0,2,4-7")
    cpus: dict[int, None] = {}
    for part in text.split(","):
        first, _, last = part.partition("-")
        span = range(int(first), int(last or first) + 1)
        if not span:
            raise CpuListError(f"{part} runs backwards")
        cpus.update(dict.fromkeys(span))
    return tuple(cpus)


def format_cpu_list(cpus: Iterable[int]) -> str:
    """CPUs as a list such as `0,2,4-7`, keeping their order and joining runs."""
    parts: list[str] = []
    run: list[int] = []
    for cpu in cpus:
        if run and cpu == run[-1] + 1:
            run.append(cpu)
            continue
        if run:
            parts.append(_span(run))
        run = [cpu]
    if run:
        parts.append(_span(run))
    return ",".join(parts)


def _span(run: list[int]) -> str:
    return str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}"


@dataclass(frozen=True)
class CoreClass:
    """Physical cores of one speed.

    `cores` holds each core's logical CPUs, lowest first, ordered by their first CPU.
    It is empty when the OS gives only counts (macOS), which `counts` then holds as
    (physical, logical)."""

    name: str
    cores: tuple[tuple[int, ...], ...] = ()
    counts: tuple[int, int] | None = None

    @property
    def physical(self) -> int:
        return len(self.cores) if self.counts is None else self.counts[0]

    @property
    def logical(self) -> int:
        return sum(map(len, self.cores)) if self.counts is None else self.counts[1]


@dataclass(frozen=True)
class Topology:
    """The machine's Core classes, fastest first, and where the probe found them."""

    classes: tuple[CoreClass, ...]
    source: str
    # False when the probe knows the CPUs but not which are SMT siblings, so each CPU
    # counts as its own core.
    smt_known: bool = True
    # False when the probe fell back to one class of cores it knows nothing about.
    classes_known: bool = True

    @property
    def named_cpus(self) -> bool:
        """Whether the probe knows which logical CPU is which, as pinning needs."""
        return all(c.cores for c in self.classes)

    def cpus(self) -> set[int]:
        return {cpu for c in self.classes for core in c.cores for cpu in core}

    def describe(self) -> str:
        """Such as `P-cores 6 cores/12 CPUs (0-11); E-cores 8 cores/8 CPUs (12-19)`."""
        parts = []
        for c in self.classes:
            listed = sorted(cpu for core in c.cores for cpu in core)
            where = f" ({format_cpu_list(listed)})" if listed else ""
            parts.append(f"{c.name} {c.physical} cores/{c.logical} CPUs{where}")
        return "; ".join(parts)


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _read_cpu_list(path: Path) -> tuple[int, ...] | None:
    text = _read(path)
    if not text:
        return None
    try:
        return parse_cpu_list(text)
    except CpuListError:
        return None


def _grouped[K](
    cores: list[tuple[int, ...]], key: Mapping[int, K]
) -> dict[K | None, list[tuple[int, ...]]]:
    """`cores` grouped by `key` of their first CPU; None for those it doesn't name."""
    groups: dict[K | None, list[tuple[int, ...]]] = {}
    for core in cores:
        groups.setdefault(key.get(core[0]), []).append(core)
    return groups


def cpu_number(name: str) -> int | None:
    """The CPU a sysfs `cpuN` directory is for, such as 3 for `cpu3`; None for others."""
    match = _CPU_DIR.match(name)
    return int(match[1]) if match else None


# The /proc/cpuinfo fields that say which physical core a CPU is on; x86 has them.
CPUINFO_FIELDS = ("processor", "physical id", "core id")
_CPUINFO_FIELD = re.compile(rf"^({'|'.join(CPUINFO_FIELDS)})\s*:\s*(\d+)\s*$", re.MULTILINE)


def cpuinfo_cores(cpuinfo: str, allowed: Collection[int]) -> tuple[tuple[int, ...], ...] | None:
    """The physical cores `/proc/cpuinfo` gives the `allowed` CPUs, by `physical id` and
    `core id`, ordered as `CoreClass.cores` is; None unless every allowed CPU has both,
    as on ARM, where it has neither."""
    ids: dict[int, tuple[int, int]] = {}
    for block in cpuinfo.split("\n\n"):
        fields = dict(_CPUINFO_FIELD.findall(block))
        if all(field in fields for field in CPUINFO_FIELDS):
            ids[int(fields["processor"])] = (int(fields["physical id"]), int(fields["core id"]))
    if not allowed or not all(cpu in ids for cpu in allowed):
        return None
    cores: dict[tuple[int, int], list[int]] = {}
    for cpu in sorted(allowed):
        cores.setdefault(ids[cpu], []).append(cpu)
    return tuple(sorted((tuple(cpus) for cpus in cores.values()), key=lambda core: core[0]))


def linux_topology(
    sysfs: Path, allowed: Collection[int] | None = None, cpuinfo: Path | None = None
) -> Topology:
    """The Core classes sysfs (mounted at `sysfs`) describes, keeping only `allowed`
    CPUs: by default every CPU it lists.

    Core classes come from the Intel hybrid PMUs' CPU lists, else from `cpu_capacity`
    where it differs between CPUs; SMT siblings from each CPU's topology. Without CPU
    sysfs, the SMT siblings come from `cpuinfo` (`/proc/cpuinfo`) where it says."""
    cpu_root = sysfs / "devices/system/cpu"
    try:
        present = sorted(
            number for entry in cpu_root.iterdir() if (number := cpu_number(entry.name)) is not None
        )
    except OSError:
        present = []
    usable = [cpu for cpu in present if allowed is None or cpu in allowed]
    cores: dict[tuple[int, ...], None] = {}
    for cpu in usable:
        siblings = next(
            (
                found
                for name in SIBLING_FILES
                if (found := _read_cpu_list(cpu_root / f"cpu{cpu}/topology/{name}"))
            ),
            (cpu,),
        )
        core = tuple(sorted(s for s in siblings if s in usable)) or (cpu,)
        cores.setdefault(core)
    by_first = sorted(cores, key=lambda core: core[0])
    if not by_first and allowed:
        # No CPU sysfs, as in some containers: the allowed CPUs are still known, and
        # /proc/cpuinfo may still say which are SMT siblings.
        text = None if cpuinfo is None else _read(cpuinfo)
        if text and (found := cpuinfo_cores(text, allowed)):
            source = "/proc/cpuinfo, no CPU sysfs, one Core class"
            return Topology((CoreClass("all cores", cores=found),), source)
        unknown = tuple((cpu,) for cpu in sorted(allowed))
        source = "sched_getaffinity, no CPU sysfs, so SMT unknown"
        return Topology((CoreClass("all cores", cores=unknown),), source, smt_known=False)

    pmu_lists = {
        name: found
        for pmu, name in HYBRID_PMUS
        if (found := _read_cpu_list(sysfs / f"devices/{pmu}/cpus"))
    }
    if pmu_lists:
        kinds = {cpu: name for name, cpus in pmu_lists.items() for cpu in cpus}
        groups = _grouped(by_first, kinds)
        order = [*(name for _, name in HYBRID_PMUS), None]
        classes = tuple(
            CoreClass(str(name or "other cores"), cores=tuple(groups[name]))
            for name in order
            if name in groups
        )
        return Topology(classes, "sysfs cpu_core/cpu_atom")

    capacities = {
        core[0]: int(text)
        for core in by_first
        if (text := _read(cpu_root / f"cpu{core[0]}/cpu_capacity")) and text.isdigit()
    }
    if len(capacities) == len(by_first) and len(set(capacities.values())) > 1:
        groups = _grouped(by_first, capacities)
        classes = tuple(
            CoreClass(f"capacity {capacity}", cores=tuple(groups[capacity]))
            for capacity in sorted(set(capacities.values()), reverse=True)
        )
        return Topology(classes, "sysfs cpu_capacity")
    return Topology(
        (CoreClass("all cores", cores=tuple(by_first)),), "sysfs topology, one Core class"
    )


# A SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX record: Relationship and Size, then for a
# PROCESSOR_RELATIONSHIP its Flags, EfficiencyClass, 20 reserved bytes and GroupCount,
# then GroupCount GROUP_AFFINITY entries of a pointer-sized Mask, a Group and 6
# reserved bytes: 16 bytes each in 64-bit Python, 12 in 32-bit.
_RECORD_HEAD = struct.Struct("<II")
_PROCESSOR = struct.Struct("<BB20xH")
_GROUP_AFFINITY = {16: struct.Struct("<QH6x"), 12: struct.Struct("<IH6x")}
_GROUP_MASK_OFFSET = 32
RELATION_PROCESSOR_CORE = 0
# Processors per Windows processor group: CPU n of group g is CPU 64g + n.
GROUP_SIZE = 64


def _record_cpus(record: bytes, groups: int) -> list[int]:
    """The CPUs in a processor record's `groups` GROUP_AFFINITY entries, whose size the
    record's own size gives; none if that size is one this parser doesn't know."""
    entry = _GROUP_AFFINITY.get((len(record) - _GROUP_MASK_OFFSET) // groups) if groups else None
    if entry is None:
        return []
    cpus: list[int] = []
    for index in range(groups):
        mask, group = entry.unpack_from(record, _GROUP_MASK_OFFSET + index * entry.size)
        cpus += [group * GROUP_SIZE + bit for bit in range(GROUP_SIZE) if mask >> bit & 1]
    return cpus


def windows_topology(buffer: bytes, allowed: Collection[int] | None = None) -> Topology:
    """The Core classes in `GetLogicalProcessorInformationEx(RelationProcessorCore)`'s
    `buffer`, keeping only `allowed` processors: by default all of them.

    Processor n of group g is CPU 64g + n. A higher `EfficiencyClass` is a faster core;
    it is 0 everywhere on a uniform CPU."""
    by_class: dict[int, list[tuple[int, ...]]] = {}
    offset = 0
    while offset + _RECORD_HEAD.size <= len(buffer):
        relationship, size = _RECORD_HEAD.unpack_from(buffer, offset)
        if size < _RECORD_HEAD.size:
            break
        if relationship == RELATION_PROCESSOR_CORE:
            _flags, efficiency, groups = _PROCESSOR.unpack_from(buffer, offset + _RECORD_HEAD.size)
            cpus = _record_cpus(buffer[offset : offset + size], groups)
            core = tuple(cpu for cpu in cpus if allowed is None or cpu in allowed)
            if core:
                by_class.setdefault(efficiency, []).append(core)
        offset += size
    source = "GetLogicalProcessorInformationEx"
    if len(by_class) <= 1:
        cores = sorted((core for group in by_class.values() for core in group), key=min)
        return Topology((CoreClass("all cores", cores=tuple(cores)),), f"{source}, one Core class")
    classes = tuple(
        CoreClass(
            f"efficiency class {efficiency}", cores=tuple(sorted(by_class[efficiency], key=min))
        )
        for efficiency in sorted(by_class, reverse=True)
    )
    return Topology(classes, source)


def _count(sysctl: Sysctl, name: str) -> int | None:
    value = sysctl(name)
    return value if isinstance(value, int) and value > 0 else None


def macos_topology(sysctl: Sysctl) -> Topology:
    """The Core classes macOS's `hw.perflevelN` sysctls give, fastest first, as counts:
    macOS can't say which CPU is which, and can't pin anyway."""
    classes: list[CoreClass] = []
    for level in range(_count(sysctl, "hw.nperflevels") or 0):
        physical = _count(sysctl, f"hw.perflevel{level}.physicalcpu")
        logical = _count(sysctl, f"hw.perflevel{level}.logicalcpu") or physical
        if physical is None or logical is None:
            break
        name = sysctl(f"hw.perflevel{level}.name")
        classes.append(CoreClass(str(name or f"perflevel {level}"), counts=(physical, logical)))
    else:
        if classes:
            return Topology(tuple(classes), "sysctl hw.perflevel")
    physical = _count(sysctl, "hw.physicalcpu") or os.cpu_count() or 1
    logical = _count(sysctl, "hw.logicalcpu") or physical
    return Topology(
        (CoreClass("all cores", counts=(physical, logical)),),
        "sysctl hw.physicalcpu, one Core class",
        classes_known=False,
    )


def sysctl(name: str) -> int | str | None:
    """A macOS sysctl through `sysctlbyname`: an integer, else a string; None if unset."""
    libc = ctypes.CDLL(None, use_errno=True)
    size = ctypes.c_size_t(0)
    if libc.sysctlbyname(name.encode(), None, ctypes.byref(size), None, 0) != 0 or not size.value:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if libc.sysctlbyname(name.encode(), buffer, ctypes.byref(size), None, 0) != 0:
        return None
    raw = buffer.raw[: size.value]
    if name.endswith(".name"):
        return raw.rstrip(b"\0").decode(errors="replace")
    return int.from_bytes(raw, sys.byteorder) if size.value in {4, 8} else None


def probe_topology() -> Topology:
    """This machine's Core classes, limited to the CPUs the worker may use. Where the OS
    has no probe, or the probe finds nothing, every CPU is one class of unknown cores."""
    topology: Topology | None = None
    if sys.platform == "linux":
        topology = linux_topology(Path("/sys"), os.sched_getaffinity(0), Path("/proc/cpuinfo"))
    elif sys.platform == "win32":
        from plyforge_worker import windows  # noqa: PLC0415  # Windows only

        topology = windows_topology(windows.processor_cores(), windows.allowed_cpus())
    elif sys.platform == "darwin":
        topology = macos_topology(sysctl)
    if topology is not None and all(c.physical for c in topology.classes):
        return topology
    count = os.process_cpu_count() or 1
    return Topology(
        (CoreClass("all cores", counts=(count, count)),),
        "os.process_cpu_count",
        classes_known=False,
    )


# The OSes where the worker can pin processes to CPUs.
PINNING_PLATFORMS = frozenset({"linux", "win32"})


class Cores(enum.StrEnum):
    """Which Core classes the worker plays on, unless `--cpus` names the CPUs."""

    FAST = "fast"
    ALL = "all"


class CpuChoiceError(Exception):
    """The operator asked for CPUs the worker can't play on."""


@dataclass(frozen=True)
class CpuRequest:
    """The operator's say: `--threads`, `--cores` and `--cpus`."""

    threads: int | None = None
    cores: Cores = Cores.FAST
    cpus: tuple[int, ...] | None = None


@dataclass(frozen=True)
class CpuPlan:
    """The threads the worker plays on and, where it can pin, which CPUs: slot i's CPU
    is `cpus[i]`. `idle` says what it leaves unused, by Core class. `smt_unknown` is
    set when the worker chose the CPUs without knowing which are SMT siblings, so it
    may play on both threads of a core."""

    threads: int
    cpus: tuple[int, ...] | None
    idle: tuple[str, ...]
    smt_unknown: bool = False

    def describe(self) -> str:
        where = "unpinned" if self.cpus is None else f"CPUs {format_cpu_list(self.cpus)}"
        idle = "; ".join(self.idle) or "nothing"
        return f"Playing on {self.threads} threads, {where}. Left idle: {idle}"


def _idle_named(topology: Topology, used: set[int]) -> tuple[str, ...]:
    idle: list[str] = []
    for core_class in topology.classes:
        unused = [core for core in core_class.cores if not used.intersection(core)]
        siblings = sum(
            len(set(core) - used) for core in core_class.cores if used.intersection(core)
        )
        idle.append(_idle_text(core_class, len(unused), siblings))
    return _nonempty(idle)


def _nonempty(texts: list[str]) -> tuple[str, ...]:
    return tuple(text for text in texts if text)


def _idle_text(core_class: CoreClass, unused: int, siblings: int) -> str:
    parts = []
    if unused == core_class.physical:
        parts.append(f"all {unused} cores")
    elif unused:
        parts.append(f"{unused} of {core_class.physical} cores")
    if siblings and unused < core_class.physical:
        parts.append(f"{siblings} SMT siblings")
    return f"{core_class.name}: {', '.join(parts)}" if parts else ""


def _chosen_cpus(
    topology: Topology, named: tuple[int, ...], threads: int | None
) -> tuple[int, ...]:
    unknown = sorted(set(named) - topology.cpus())
    if unknown:
        listed = ", ".join(map(str, unknown))
        raise CpuChoiceError(f"--cpus names CPUs this worker can't use: {listed}")
    threads = len(named) if threads is None else threads
    if threads > len(named):
        raise CpuChoiceError(f"--threads {threads} is more than the {len(named)} CPUs --cpus names")
    return named[:threads]


def choose_cpus(
    topology: Topology, request: CpuRequest, *, platform_name: str = sys.platform
) -> CpuPlan:
    """The CPUs to play on: by default one CPU per physical core of the fastest Core
    class, never an SMT sibling. `--threads` takes the first so many of those, `--cores
    all` adds the slower classes after it, and only `--cpus` may name SMT siblings.
    Where the worker can't pin (macOS), the plan is a thread count only."""
    can_pin = platform_name in PINNING_PLATFORMS and topology.named_cpus
    if request.threads is not None and request.threads < 1:
        raise CpuChoiceError("--threads must be at least 1")
    if request.cpus is not None:
        if platform_name == "darwin":
            raise CpuChoiceError("--cpus doesn't work on macOS, which can't pin processes to CPUs")
        if not can_pin:
            raise CpuChoiceError(
                "--cpus needs to know which CPU is which, and the probe can't tell"
            )
        cpus = _chosen_cpus(topology, request.cpus, request.threads)
        return CpuPlan(len(cpus), cpus, _idle_named(topology, set(cpus)))
    classes = topology.classes if request.cores == Cores.ALL else topology.classes[:1]
    available = sum(c.physical for c in classes)
    threads = available if request.threads is None else request.threads
    if threads > available:
        names = " and ".join(c.name for c in classes)
        more = "--cpus" if request.cores == Cores.ALL else "--cores all or --cpus"
        raise CpuChoiceError(
            f"--threads {threads} is more than the {available} physical cores of {names}; "
            f"use {more} for more"
        )
    if can_pin:
        cpus = tuple(core[0] for c in classes for core in c.cores)[:threads]
        idle = _idle_named(topology, set(cpus))
        return CpuPlan(threads, cpus, idle, smt_unknown=not topology.smt_known)
    unpinned_idle: list[str] = []
    left = threads
    for core_class in topology.classes:
        used = min(left, core_class.physical) if core_class in classes else 0
        left -= used
        siblings = core_class.logical - core_class.physical if used else 0
        unpinned_idle.append(_idle_text(core_class, core_class.physical - used, siblings))
    return CpuPlan(threads, None, _nonempty(unpinned_idle))


def core_layout(topology: Topology, plan: CpuPlan) -> CoreLayout:
    """The Core classes as the instance shows them, with the cores the plan plays on:
    those holding one of its CPUs, or where it can't pin, the fastest classes' cores
    first, one per thread."""
    left = plan.threads
    classes: list[CoreClassUse] = []
    for core_class in topology.classes:
        if plan.cpus is not None and core_class.cores:
            used = set(plan.cpus)
            in_use = sum(1 for core in core_class.cores if used.intersection(core))
        else:
            in_use = min(left, core_class.physical)
            left -= in_use
        listed = sorted(cpu for core in core_class.cores for cpu in core)
        classes.append(
            CoreClassUse(
                name=core_class.name,
                cores=core_class.physical,
                cpus=core_class.logical,
                in_use=in_use,
                cpu_list=listed or None,
            )
        )
    return CoreLayout(classes=classes, known=topology.classes_known and topology.smt_known)

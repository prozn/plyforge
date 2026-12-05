"""The CPU topology probe, run against recorded topologies, and the choice of CPUs.

`tools/fake_topology.py` says where each recorded topology came from.
"""

import os
import sys
from typing import TYPE_CHECKING

import pytest
from fake_topology import cpuinfo, macos_sysctl, sysfs_tree, windows_buffer

from plyforge_protocol import CoreClassUse, CoreLayout
from plyforge_worker.cpus import (
    CoreClass,
    Cores,
    CpuChoiceError,
    CpuRequest,
    Topology,
    choose_cpus,
    core_layout,
    linux_topology,
    macos_topology,
    probe_topology,
    windows_topology,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_a_linux_machine_whose_cores_cant_be_told_apart_is_one_class(tmp_path: Path) -> None:
    topology = linux_topology(sysfs_tree("linux-x86_64-vm-4cpu", tmp_path))

    assert topology.classes == (CoreClass("all cores", cores=((0,), (1,), (2,), (3,))),)
    assert (topology.classes[0].physical, topology.classes[0].logical) == (4, 4)
    assert topology.source == "sysfs topology, one Core class"


def test_intel_hybrid_classes_come_from_the_pmu_cpu_lists(tmp_path: Path) -> None:
    topology = linux_topology(sysfs_tree("linux-i5-14600k-hybrid", tmp_path))

    p_cores, e_cores = topology.classes
    assert p_cores.name == "P-cores"
    assert p_cores.cores == ((0, 1), (2, 3), (4, 5), (6, 7), (8, 9), (10, 11))
    assert (p_cores.physical, p_cores.logical) == (6, 12)
    assert e_cores.name == "E-cores"
    assert (e_cores.physical, e_cores.logical) == (8, 8)
    assert topology.source == "sysfs cpu_core/cpu_atom"


def test_arm_classes_come_from_cpu_capacity_fastest_first(tmp_path: Path) -> None:
    topology = linux_topology(sysfs_tree("linux-rk3588-arm64", tmp_path))

    fast, slow = topology.classes
    assert fast == CoreClass("capacity 1024", cores=((4,), (5,), (6,), (7,)))
    assert slow == CoreClass("capacity 414", cores=((0,), (1,), (2,), (3,)))
    assert topology.source == "sysfs cpu_capacity"


def test_cpus_the_worker_may_not_use_are_left_out(tmp_path: Path) -> None:
    tree = sysfs_tree("linux-i5-14600k-hybrid", tmp_path)

    topology = linux_topology(tree, allowed={0, 1, 2, 12, 13})

    p_cores, e_cores = topology.classes
    assert p_cores.cores == ((0, 1), (2,))
    assert e_cores.cores == ((12,), (13,))


def test_windows_classes_come_from_the_efficiency_class_highest_first() -> None:
    """A recorded i9-13900K: 8 P-cores with HT and 16 E-cores."""
    topology = windows_topology(windows_buffer("windows-i9-13900k"))

    p_cores, e_cores = topology.classes
    assert p_cores == CoreClass(
        "efficiency class 1", cores=tuple((cpu, cpu + 1) for cpu in range(0, 16, 2))
    )
    assert e_cores == CoreClass("efficiency class 0", cores=tuple((cpu,) for cpu in range(16, 32)))
    assert topology.source == "GetLogicalProcessorInformationEx"


def test_windows_leaves_out_processors_outside_the_affinity_mask() -> None:
    topology = windows_topology(windows_buffer("windows-i9-13900k"), allowed={0, 2, 3, 16})

    assert [c.cores for c in topology.classes] == [((0,), (2, 3)), ((16,),)]


def test_32_bit_python_reads_windows_records_with_4_byte_masks() -> None:
    topology = windows_topology(windows_buffer("windows-i5-1235u-x86"))

    assert [c.cores for c in topology.classes] == [
        ((0, 1), (2, 3)),
        tuple((cpu,) for cpu in range(4, 12)),
    ]


def test_without_cpu_sysfs_cpuinfo_names_the_smt_siblings(tmp_path: Path) -> None:
    """As in a container that masks /sys/devices/system/cpu: x86's /proc/cpuinfo still
    says which CPUs share a core."""
    topology = linux_topology(
        tmp_path, allowed={0, 1, 4, 5}, cpuinfo=cpuinfo("linux-x86_64-4core-smt")
    )

    assert topology.classes == (CoreClass("all cores", cores=((0, 4), (1, 5))),)
    assert topology.smt_known
    plan = choose_cpus(topology, CpuRequest(), platform_name="linux")
    assert plan.cpus == (0, 1)
    assert not plan.smt_unknown


def test_without_cpu_sysfs_a_recorded_vms_cpus_are_each_a_core(tmp_path: Path) -> None:
    topology = linux_topology(
        tmp_path, allowed={0, 1, 2, 3}, cpuinfo=cpuinfo("linux-x86_64-vm-4cpu")
    )

    assert topology.classes == (CoreClass("all cores", cores=((0,), (1,), (2,), (3,))),)
    assert topology.source == "/proc/cpuinfo, no CPU sysfs, one Core class"


@pytest.mark.parametrize("info", [None, "linux-rk3588-arm64"])
def test_without_cpu_sysfs_or_core_ids_each_cpu_counts_as_a_core(
    tmp_path: Path, info: str | None
) -> None:
    """The CPUs the worker may use are still known, so it can still pin to them, but
    not which are SMT siblings, as on ARM, whose /proc/cpuinfo has no core ids."""
    topology = linux_topology(
        tmp_path, allowed={4, 5, 6, 7}, cpuinfo=None if info is None else cpuinfo(info)
    )

    assert topology.classes == (CoreClass("all cores", cores=((4,), (5,), (6,), (7,))),)
    assert topology.source == "sched_getaffinity, no CPU sysfs, so SMT unknown"
    assert choose_cpus(topology, CpuRequest(), platform_name="linux").smt_unknown
    chosen = choose_cpus(topology, CpuRequest(cpus=(4, 5)), platform_name="linux")
    assert not chosen.smt_unknown  # the operator chose them


def test_macos_classes_are_its_perflevels_as_counts() -> None:
    sysctls = macos_sysctl("macos-m1-pro-10core")

    topology = macos_topology(sysctls.get)

    assert topology.classes == (
        CoreClass("Performance", counts=(8, 8)),
        CoreClass("Efficiency", counts=(2, 2)),
    )
    assert not topology.named_cpus
    assert topology.source == "sysctl hw.perflevel"


def test_a_mac_vm_is_one_class_of_its_cores() -> None:
    sysctls = macos_sysctl("macos-m1-pro-vm-10cpu")

    topology = macos_topology(sysctls.get)

    assert topology.classes == (CoreClass("Standard", counts=(10, 10)),)
    plan = choose_cpus(topology, CpuRequest(), platform_name="darwin")
    assert (plan.threads, plan.cpus, plan.idle) == (10, None, ())  # Efficiency cores too


def test_a_mac_without_perflevels_is_one_class() -> None:
    sysctls = {"hw.physicalcpu": 4, "hw.logicalcpu": 8}

    topology = macos_topology(sysctls.get)

    assert topology.classes == (CoreClass("all cores", counts=(4, 8)),)
    assert topology.source == "sysctl hw.physicalcpu, one Core class"


def hybrid(tmp_path: Path) -> Topology:
    """An i5-14600K: P-cores 0-11 in SMT pairs, E-cores 12-19."""
    return linux_topology(sysfs_tree("linux-i5-14600k-hybrid", tmp_path))


def mac() -> Topology:
    """An M1 Pro: 8 Performance and 2 Efficiency cores."""
    return macos_topology(macos_sysctl("macos-m1-pro-10core").get)


def test_by_default_a_worker_plays_on_one_cpu_per_fast_core(tmp_path: Path) -> None:
    plan = choose_cpus(hybrid(tmp_path), CpuRequest(), platform_name="linux")

    assert plan.cpus == (0, 2, 4, 6, 8, 10)
    assert plan.threads == len(plan.cpus)
    assert plan.idle == ("P-cores: 6 SMT siblings", "E-cores: all 8 cores")


def test_on_windows_too_the_default_leaves_smt_siblings_and_e_cores_idle() -> None:
    topology = windows_topology(windows_buffer("windows-i9-13900k"))

    plan = choose_cpus(topology, CpuRequest(), platform_name="win32")

    assert plan.cpus == tuple(range(0, 16, 2))
    assert plan.idle == ("efficiency class 1: 8 SMT siblings", "efficiency class 0: all 16 cores")


def test_threads_takes_that_many_fast_cores(tmp_path: Path) -> None:
    plan = choose_cpus(hybrid(tmp_path), CpuRequest(threads=4), platform_name="linux")

    assert plan.cpus == (0, 2, 4, 6)
    assert plan.idle == ("P-cores: 2 of 6 cores, 4 SMT siblings", "E-cores: all 8 cores")


def test_threads_never_reaches_smt_siblings(tmp_path: Path) -> None:
    with pytest.raises(CpuChoiceError, match="--cores all or --cpus"):
        choose_cpus(hybrid(tmp_path), CpuRequest(threads=7), platform_name="linux")
    with pytest.raises(CpuChoiceError, match="--cpus"):
        choose_cpus(
            hybrid(tmp_path), CpuRequest(threads=15, cores=Cores.ALL), platform_name="linux"
        )


def test_cores_all_adds_the_slower_classes_after_the_fast_one(tmp_path: Path) -> None:
    plan = choose_cpus(hybrid(tmp_path), CpuRequest(cores=Cores.ALL), platform_name="linux")

    assert plan.cpus == (0, 2, 4, 6, 8, 10, *range(12, 20))
    assert plan.idle == ("P-cores: 6 SMT siblings",)


def test_cpus_names_exactly_the_cpus_smt_siblings_included(tmp_path: Path) -> None:
    plan = choose_cpus(hybrid(tmp_path), CpuRequest(cpus=(0, 1, 12)), platform_name="linux")

    assert plan.cpus == (0, 1, 12)
    assert plan.threads == len(plan.cpus)


def test_threads_with_cpus_takes_the_first_of_them(tmp_path: Path) -> None:
    topology = hybrid(tmp_path)

    plan = choose_cpus(topology, CpuRequest(threads=2, cpus=(5, 4, 3)), platform_name="linux")

    assert plan.cpus == (5, 4)
    with pytest.raises(CpuChoiceError, match="--threads 4"):
        choose_cpus(topology, CpuRequest(threads=4, cpus=(5, 4, 3)), platform_name="linux")


def test_cpus_the_worker_cannot_use_are_refused(tmp_path: Path) -> None:
    with pytest.raises(CpuChoiceError, match="20, 31"):
        choose_cpus(hybrid(tmp_path), CpuRequest(cpus=(0, 20, 31)), platform_name="linux")


def test_macos_defaults_to_its_performance_cores_unpinned() -> None:
    plan = choose_cpus(mac(), CpuRequest(), platform_name="darwin")

    assert plan.threads == 8  # noqa: PLR2004  # the M1 Pro's Performance cores
    assert plan.cpus is None
    assert plan.idle == ("Efficiency: all 2 cores",)
    every_core = choose_cpus(mac(), CpuRequest(cores=Cores.ALL), platform_name="darwin")
    assert every_core.threads == 10  # noqa: PLR2004  # the M1 Pro's 8 + 2 cores


def test_cpus_on_macos_is_an_error() -> None:
    with pytest.raises(CpuChoiceError, match="macOS"):
        choose_cpus(mac(), CpuRequest(cpus=(0, 1)), platform_name="darwin")


def test_the_core_layout_counts_the_cores_each_class_plays_on(tmp_path: Path) -> None:
    topology = hybrid(tmp_path)
    default = choose_cpus(topology, CpuRequest(), platform_name="linux")
    every_core = choose_cpus(topology, CpuRequest(cores=Cores.ALL), platform_name="linux")

    assert core_layout(topology, default) == CoreLayout(
        classes=[
            CoreClassUse(name="P-cores", cores=6, cpus=12, in_use=6, cpu_list=list(range(12))),
            CoreClassUse(name="E-cores", cores=8, cpus=8, in_use=0, cpu_list=list(range(12, 20))),
        ],
        known=True,
    )
    assert [c.in_use for c in core_layout(topology, every_core).classes] == [6, 8]


def test_smt_siblings_named_with_cpus_count_as_one_core_in_use(tmp_path: Path) -> None:
    topology = hybrid(tmp_path)

    plan = choose_cpus(topology, CpuRequest(cpus=(0, 1, 12)), platform_name="linux")

    assert [c.in_use for c in core_layout(topology, plan).classes] == [1, 1]


def test_unpinned_a_layout_fills_the_fastest_classes_first() -> None:
    plan = choose_cpus(mac(), CpuRequest(threads=9, cores=Cores.ALL), platform_name="darwin")

    layout = core_layout(mac(), plan)

    assert layout.classes == [
        CoreClassUse(name="Performance", cores=8, cpus=8, in_use=8),
        CoreClassUse(name="Efficiency", cores=2, cpus=2, in_use=1),
    ]
    assert layout.known


def test_a_layout_is_unknown_when_the_probe_fell_back_or_cant_tell_smt(tmp_path: Path) -> None:
    # As the probe falls back when the OS names no Core classes.
    no_perflevels = Topology(
        (CoreClass("all cores", counts=(4, 8)),), "sysctl hw.physicalcpu", classes_known=False
    )
    smt_unknown = linux_topology(tmp_path / "missing", allowed={0, 1, 2, 3})

    for topology, platform_name in ((no_perflevels, "darwin"), (smt_unknown, "linux")):
        plan = choose_cpus(topology, CpuRequest(), platform_name=platform_name)
        assert not core_layout(topology, plan).known


@pytest.mark.native
def test_the_probe_reads_this_machines_topology() -> None:
    """Runs on the real machine: `just test-worker` includes it."""
    topology = probe_topology()

    assert topology.classes
    assert all(c.physical >= 1 and c.logical >= c.physical for c in topology.classes)
    if sys.platform == "linux":
        assert topology.named_cpus
        assert topology.cpus() <= os.sched_getaffinity(0)


@pytest.mark.parametrize("threads", [0, -1])
def test_threads_below_one_is_an_error_with_or_without_cpus(tmp_path: Path, threads: int) -> None:
    topology = hybrid(tmp_path)

    for request in (CpuRequest(threads=threads), CpuRequest(threads=threads, cpus=(0, 2))):
        with pytest.raises(CpuChoiceError, match="at least 1"):
            choose_cpus(topology, request, platform_name="linux")

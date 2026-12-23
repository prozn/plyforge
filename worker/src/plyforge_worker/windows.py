"""Win32 calls through ctypes: the processor topology, hard affinity, EcoQoS and jobs.

Windows only. Each function raises OSError when a call fails. CPU n of processor group
g is CPU 64g + n, as the topology probe numbers them. Affinity masks cover one group,
the process's primary group, so the worker plays only on CPUs in its own group.
"""

import ctypes
import sys
from contextlib import contextmanager
from ctypes import wintypes
from typing import TYPE_CHECKING

from plyforge_worker.cpus import GROUP_SIZE, RELATION_PROCESSOR_CORE

if TYPE_CHECKING:
    from collections.abc import Collection, Generator

ERROR_INSUFFICIENT_BUFFER = 122
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
THREAD_SUSPEND_RESUME = 0x0002
TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPTHREAD = 0x4
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
CREATE_SUSPENDED = 0x00000004
# What ResumeThread returns when it fails: (DWORD)-1.
RESUME_THREAD_FAILED = 0xFFFFFFFF
# Set/GetProcessInformation's PROCESS_INFORMATION_CLASS ProcessPowerThrottling.
PROCESS_POWER_THROTTLING = 4
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1


class _GroupAffinity(ctypes.Structure):
    _fields_ = (
        ("Mask", ctypes.c_size_t),
        ("Group", wintypes.WORD),
        ("Reserved", wintypes.WORD * 3),
    )


class _PowerThrottlingState(ctypes.Structure):
    _fields_ = (
        ("Version", wintypes.ULONG),
        ("ControlMask", wintypes.ULONG),
        ("StateMask", wintypes.ULONG),
    )


class _ThreadEntry(ctypes.Structure):
    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", wintypes.LONG),
        ("tpDeltaPri", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
    )


class _ProcessEntry(ctypes.Structure):
    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    )


def _kernel32() -> ctypes.CDLL:
    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        raise OSError("not Windows")
    kernel32 = loader("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentThread.restype = wintypes.HANDLE
    kernel32.GetThreadGroupAffinity.argtypes = (wintypes.HANDLE, ctypes.POINTER(_GroupAffinity))
    kernel32.GetProcessGroupAffinity.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.USHORT),
        ctypes.POINTER(wintypes.USHORT),
    )
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.SetProcessAffinityMask.argtypes = (wintypes.HANDLE, ctypes.c_size_t)
    kernel32.GetProcessAffinityMask.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(ctypes.c_size_t),
    )
    kernel32.SetProcessInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.GetProcessInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    kernel32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    return kernel32


def _last_error() -> int:
    if sys.platform != "win32":
        raise OSError("not Windows")
    return ctypes.get_last_error()


def _failed(call: str) -> OSError:
    return OSError(_last_error(), f"{call} failed")


def processor_cores() -> bytes:
    """`GetLogicalProcessorInformationEx(RelationProcessorCore)`'s records."""
    kernel32 = _kernel32()
    length = wintypes.DWORD(0)
    kernel32.GetLogicalProcessorInformationEx(RELATION_PROCESSOR_CORE, None, ctypes.byref(length))
    if _last_error() != ERROR_INSUFFICIENT_BUFFER:
        raise _failed("GetLogicalProcessorInformationEx")
    buffer = ctypes.create_string_buffer(length.value)
    if not kernel32.GetLogicalProcessorInformationEx(
        RELATION_PROCESSOR_CORE, buffer, ctypes.byref(length)
    ):
        raise _failed("GetLogicalProcessorInformationEx")
    return buffer.raw[: length.value]


def _worker_group(kernel32: ctypes.CDLL) -> int:
    """The calling thread's processor group, which the worker's affinity mask is over."""
    affinity = _GroupAffinity()
    if not kernel32.GetThreadGroupAffinity(kernel32.GetCurrentThread(), ctypes.byref(affinity)):
        raise _failed("GetThreadGroupAffinity")
    return affinity.Group


def _process_group(kernel32: ctypes.CDLL, handle: int) -> int:
    """The processor group of a process just created, which has one."""
    count = wintypes.USHORT(1)
    groups = (wintypes.USHORT * 1)()
    if not kernel32.GetProcessGroupAffinity(handle, ctypes.byref(count), groups):
        raise _failed("GetProcessGroupAffinity")
    return groups[0]


def allowed_cpus() -> set[int]:
    """The CPUs the worker's own affinity mask allows, in its processor group."""
    kernel32 = _kernel32()
    process, system = ctypes.c_size_t(0), ctypes.c_size_t(0)
    if not kernel32.GetProcessAffinityMask(
        kernel32.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(system)
    ):
        raise _failed("GetProcessAffinityMask")
    first = _worker_group(kernel32) * GROUP_SIZE
    return {first + bit for bit in range(GROUP_SIZE) if process.value >> bit & 1}


def _group_mask(kernel32: ctypes.CDLL, handle: int, cpus: Collection[int]) -> int:
    """The affinity mask over `cpus` for the process `handle`, whose processor group
    must be theirs: Windows may start a child in another group than its parent's, and a
    mask can't reach outside the process's own group."""
    groups = {cpu // GROUP_SIZE for cpu in cpus}
    if len(groups) != 1:
        raise OSError(f"CPUs {sorted(cpus)} are not all in one processor group")
    (group,) = groups
    started = _process_group(kernel32, handle)
    if started != group:
        raise OSError(
            f"the process started in processor group {started}, so it can't be pinned to "
            f"CPUs in group {group}"
        )
    return sum(1 << (cpu - group * GROUP_SIZE) for cpu in set(cpus))


def _opt_out_of_ecoqos(kernel32: ctypes.CDLL, handle: int) -> None:
    """Turn execution-speed throttling off, which keeps the process out of EcoQoS."""
    state = _PowerThrottlingState(
        PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED, 0
    )
    if not kernel32.SetProcessInformation(
        handle, PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)
    ):
        raise _failed("SetProcessInformation")


@contextmanager
def _opened_process(kernel32: ctypes.CDLL, pid: int, access: int) -> Generator[int]:
    """A handle to process `pid` with `access` rights, closed on leaving."""
    handle = kernel32.OpenProcess(access, False, pid)
    if not handle:
        raise _failed("OpenProcess")
    try:
        yield handle
    finally:
        kernel32.CloseHandle(handle)


def opt_out_of_ecoqos(pid: int | None = None) -> None:
    """Keep process `pid`, by default the worker itself, out of EcoQoS."""
    kernel32 = _kernel32()
    if pid is None:
        _opt_out_of_ecoqos(kernel32, kernel32.GetCurrentProcess())
        return
    with _opened_process(kernel32, pid, PROCESS_SET_INFORMATION) as handle:
        _opt_out_of_ecoqos(kernel32, handle)


def ecoqos_opted_out(pid: int) -> bool:
    """Whether process `pid` has opted out of EcoQoS, as `opt_out_of_ecoqos` does."""
    kernel32 = _kernel32()
    state = _PowerThrottlingState(PROCESS_POWER_THROTTLING_CURRENT_VERSION, 0, 0)
    with _opened_process(kernel32, pid, PROCESS_QUERY_LIMITED_INFORMATION) as handle:
        if not kernel32.GetProcessInformation(
            handle, PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)
        ):
            raise _failed("GetProcessInformation")
    speed = PROCESS_POWER_THROTTLING_EXECUTION_SPEED
    return bool(state.ControlMask & speed) and not state.StateMask & speed


def _resume(kernel32: ctypes.CDLL, pid: int) -> None:
    """Resume every thread of process `pid`, which was created suspended."""
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        raise _failed("CreateToolhelp32Snapshot")
    try:
        entry = _ThreadEntry(dwSize=ctypes.sizeof(_ThreadEntry))
        more = kernel32.Thread32First(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32OwnerProcessID == pid:
                thread = kernel32.OpenThread(THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                if not thread:
                    raise _failed("OpenThread")
                try:
                    if kernel32.ResumeThread(thread) == RESUME_THREAD_FAILED:
                        raise _failed("ResumeThread")
                finally:
                    kernel32.CloseHandle(thread)
            more = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)


def start_suspended(pid: int, cpus: Collection[int] | None) -> None:
    """Set up process `pid`, created with CREATE_SUSPENDED, then resume it: a hard
    affinity mask over `cpus`, if given, which its children inherit, and EcoQoS off."""
    kernel32 = _kernel32()
    access = PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
    with _opened_process(kernel32, pid, access) as handle:
        if cpus is not None:
            mask = _group_mask(kernel32, handle, cpus)
            if not kernel32.SetProcessAffinityMask(handle, mask):
                raise _failed("SetProcessAffinityMask")
        _opt_out_of_ecoqos(kernel32, handle)
    _resume(kernel32, pid)


@contextmanager
def new_job() -> Generator[int]:
    """A job to put a process in, closed on leaving. Closing it ends no process."""
    kernel32 = _kernel32()
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise _failed("CreateJobObjectW")
    try:
        yield job
    finally:
        kernel32.CloseHandle(job)


def assign_to_job(job: int, pid: int) -> None:
    """Put process `pid` in `job`, and with it every process it starts from then on."""
    kernel32 = _kernel32()
    with _opened_process(kernel32, pid, PROCESS_SET_QUOTA | PROCESS_TERMINATE) as handle:
        if not kernel32.AssignProcessToJobObject(job, handle):
            raise _failed("AssignProcessToJobObject")


def terminate_job(job: int) -> None:
    """Kill every process in `job`."""
    if not _kernel32().TerminateJobObject(job, 1):
        raise _failed("TerminateJobObject")


def child_pids(pid: int) -> set[int]:
    """The processes whose parent is `pid`."""
    kernel32 = _kernel32()
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        raise _failed("CreateToolhelp32Snapshot")
    children: set[int] = set()
    try:
        entry = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry))
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32ParentProcessID == pid:
                children.add(entry.th32ProcessID)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return children

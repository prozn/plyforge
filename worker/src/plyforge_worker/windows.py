"""Win32 calls through ctypes: the processor topology, hard affinity and EcoQoS.

Windows only. Each function raises OSError when a call fails. Processor numbers are
those of processor group 0, the group `SetProcessAffinityMask` works in.
"""

import ctypes
import sys
from ctypes import wintypes
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection

RELATION_PROCESSOR_CORE = 0
ERROR_INSUFFICIENT_BUFFER = 122
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
THREAD_SUSPEND_RESUME = 0x0002
TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPTHREAD = 0x4
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
CREATE_SUSPENDED = 0x00000004
# SetProcessInformation's PROCESS_INFORMATION_CLASS ProcessPowerThrottling.
PROCESS_POWER_THROTTLING = 4
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
_GROUP_SIZE = 64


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
    kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    kernel32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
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


def allowed_cpus() -> set[int]:
    """The processors the worker's own affinity mask allows."""
    kernel32 = _kernel32()
    process, system = ctypes.c_size_t(0), ctypes.c_size_t(0)
    if not kernel32.GetProcessAffinityMask(
        kernel32.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(system)
    ):
        raise _failed("GetProcessAffinityMask")
    return {bit for bit in range(_GROUP_SIZE) if process.value >> bit & 1}


def _opt_out_of_ecoqos(kernel32: ctypes.CDLL, handle: int) -> None:
    """Turn execution-speed throttling off, which keeps the process out of EcoQoS."""
    state = _PowerThrottlingState(
        PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED, 0
    )
    if not kernel32.SetProcessInformation(
        handle, PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)
    ):
        raise _failed("SetProcessInformation")


def opt_out_of_ecoqos(pid: int | None = None) -> None:
    """Keep process `pid`, by default the worker itself, out of EcoQoS."""
    kernel32 = _kernel32()
    if pid is None:
        _opt_out_of_ecoqos(kernel32, kernel32.GetCurrentProcess())
        return
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not handle:
        raise _failed("OpenProcess")
    try:
        _opt_out_of_ecoqos(kernel32, handle)
    finally:
        kernel32.CloseHandle(handle)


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
                    if kernel32.ResumeThread(thread) == 0xFFFFFFFF:  # noqa: PLR2004  # (DWORD)-1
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
    handle = kernel32.OpenProcess(
        PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid
    )
    if not handle:
        raise _failed("OpenProcess")
    try:
        if cpus is not None:
            mask = sum(1 << cpu for cpu in set(cpus))
            if not kernel32.SetProcessAffinityMask(handle, mask):
                raise _failed("SetProcessAffinityMask")
        _opt_out_of_ecoqos(kernel32, handle)
    finally:
        kernel32.CloseHandle(handle)
    _resume(kernel32, pid)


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

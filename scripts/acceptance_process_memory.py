"""Read resident process memory for the production capacity verifier."""

import sys
from pathlib import Path


def resident_memory(pid: int) -> dict[str, int]:
    """Return current and lifetime peak resident memory in bytes for a live PID.

    Windows uses the process working set and Linux uses VmRSS/VmHWM. A process
    that exits or cannot be measured raises an error instead of reporting zero.
    """
    if sys.platform == "win32":
        return _windows_memory(pid)
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Process memory sampling requires Windows or Linux")
    fields = {}
    for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition(":")
        if key in {"VmRSS", "VmHWM"}:
            amount, unit = value.split()
            if unit != "kB":
                raise RuntimeError("Unexpected process memory units")
            fields[key] = int(amount) * 1024
    return {"resident_bytes": fields["VmRSS"], "peak_resident_bytes": fields["VmHWM"]}


def _windows_memory(pid: int) -> dict[str, int]:
    import ctypes
    from ctypes import wintypes

    class MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("page_fault_count", wintypes.DWORD),
            ("peak_working_set", ctypes.c_size_t),
            ("working_set", ctypes.c_size_t),
            ("peak_paged_pool", ctypes.c_size_t),
            ("paged_pool", ctypes.c_size_t),
            ("peak_nonpaged_pool", ctypes.c_size_t),
            ("nonpaged_pool", ctypes.c_size_t),
            ("pagefile_usage", ctypes.c_size_t),
            ("peak_pagefile_usage", ctypes.c_size_t),
        ]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    api.OpenProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    get_memory = api.K32GetProcessMemoryInfo
    get_memory.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(MemoryCounters),
        wintypes.DWORD,
    )
    get_memory.restype = wintypes.BOOL
    query_limited_information = 0x1000
    process = api.OpenProcess(query_limited_information, False, pid)
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = ctypes.sizeof(MemoryCounters)
        counters = MemoryCounters(size=size)
        if not get_memory(process, ctypes.byref(counters), size):
            raise ctypes.WinError(ctypes.get_last_error())
        return {
            "resident_bytes": counters.working_set,
            "peak_resident_bytes": counters.peak_working_set,
        }
    finally:
        api.CloseHandle(process)

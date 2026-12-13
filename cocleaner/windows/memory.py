"""What uses RAM on Windows, and ways to give some back."""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes as w
from dataclasses import dataclass, field
from pathlib import PureWindowsPath

from ..core.context import ActionError
from . import native

# title, text, operation, question. Windows has nothing like Ubuntu's "clear swap".
TOOLS = (
    (
        "Drop file cache", "Frees cached files. Does not speed up the system", "drop-cache",
        "Apps may be slower for a while, because files are read from disk again.",
    ),
)
ABOUT = "Windows keeps recent files in spare memory, so look at what is available"


@dataclass(frozen=True)
class Process:
    pid: int
    start: int  # start time, so a reused pid is never mistaken for this process
    parent: int
    uid: int
    name: str
    exe: str
    window: bool
    memory: int


@dataclass
class Group:
    name: str
    processes: list[Process] = field(default_factory=list)
    closable: bool = False
    known: bool = False

    @property
    def memory(self) -> int:
        return sum(p.memory for p in self.processes)

    @property
    def locked(self) -> str:
        """Why it cannot be closed here."""
        if any(p.uid for p in self.processes):
            return "System or another user"
        if any(_of_windows(p.exe) for p in self.processes):
            return "Part of Windows"
        return "" if self.closable else "Runs in the background"


class _Status(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("load", w.DWORD)] + [
        (n, ctypes.c_uint64) for n in ("total", "available", "commit", "commit_free", "virtual", "virtual_free", "extended")
    ]


class _PageFile(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.DWORD), ("total", ctypes.c_size_t), ("used", ctypes.c_size_t), ("peak", ctypes.c_size_t)]


class _Entry(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD),
        ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD), ("exe", w.WCHAR * 260),
    ]


class _Counters(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("faults", w.DWORD)] + [
        (n, ctypes.c_size_t) for n in ("peak_set", "working_set", "a", "b", "c", "d", "pagefile", "peak_pagefile", "private")
    ]


def totals(_ctx) -> dict[str, int]:
    """Bytes: total, available, swap_total, swap_free."""
    status = _Status(size=ctypes.sizeof(_Status))
    native.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    swap = [0, 0]
    page = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096

    @ctypes.WINFUNCTYPE(w.BOOL, ctypes.c_void_p, ctypes.POINTER(_PageFile), w.LPCWSTR)
    def add(_, info, _name):
        swap[0] += info.contents.total * page
        swap[1] += info.contents.used * page
        return True

    native.psapi.EnumPageFilesW(add, None)
    return {
        "total": status.total, "available": status.available,
        "swap_total": swap[0], "swap_free": swap[0] - swap[1],
    }


def _windows() -> dict[int, list[int]]:
    """Process id to its normal, visible windows."""
    found: dict[int, list[int]] = {}

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def add(window, _):
        owner = 4
        if native.user32.IsWindowVisible(window) and not native.user32.GetWindow(window, owner):
            pid = w.DWORD()
            native.user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
            found.setdefault(pid.value, []).append(window)
        return True

    native.user32.EnumWindows(add, 0)
    return found


def _started(handle) -> int:
    times = [w.FILETIME() for _ in range(4)]
    if not native.kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        return 0
    return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime


def processes(_ctx, sizes: bool = True) -> list[Process]:
    windows, found = _windows(), []
    snapshot = native.kernel32.CreateToolhelp32Snapshot(2, 0)
    entry = _Entry(size=ctypes.sizeof(_Entry))
    more = native.kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        pid, start, exe, memory, ours = entry.pid, 0, "", 0, False
        limited_query = 0x1000
        handle = native.kernel32.OpenProcess(limited_query, False, pid) if pid else None
        if handle:
            start = _started(handle)
            text, length = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
            if native.kernel32.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(length)):
                exe = text.value
            counters = _Counters(cb=ctypes.sizeof(_Counters))
            if sizes and native.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                # The private part only: shared memory would be counted once per process.
                memory = min(counters.working_set, counters.private)
            native.kernel32.CloseHandle(handle)
            terminate = 0x1
            handle = native.kernel32.OpenProcess(terminate, False, pid)
            if handle:
                ours = True
                native.kernel32.CloseHandle(handle)
        found.append(Process(pid, start, entry.parent, 0 if ours else 1, entry.exe, exe, pid in windows, memory))
        more = native.kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    native.kernel32.CloseHandle(snapshot)
    return found


def _of_windows(exe: str) -> bool:
    return not exe or PureWindowsPath(exe).is_relative_to(PureWindowsPath(native.windows_folder()))


def group(found: list[Process], _uid: int, apps=()) -> list[Group]:
    """Processes grouped by program, biggest first."""
    groups: dict[str, Group] = {}
    for process in found:
        if not process.memory:
            continue
        app = next((a for a in apps if belongs(process, a)), None)
        key = app.name if app else (process.exe and native.description(process.exe)) or process.name
        groups.setdefault(key, Group(key, known=app is not None)).processes.append(process)
    for entry in groups.values():
        entry.closable = any(p.window for p in entry.processes) and all(
            p.uid == 0 and not _of_windows(p.exe) and p.pid != os.getpid() for p in entry.processes
        )
    return sorted(groups.values(), key=lambda g: g.memory, reverse=True)


def belongs(process: Process, app) -> bool:
    if not process.exe:
        return False
    exe = PureWindowsPath(process.exe)
    if app.folder:
        folder = PureWindowsPath(app.folder)
        # "C:\" or "C:\Program Files" would claim every program.
        if len(folder.parts) >= 3 and exe.is_relative_to(folder):
            return True
    return any(exe == PureWindowsPath(p) for p in app.programs)


def running(ctx, app) -> list[Process]:
    return [p for p in processes(ctx, sizes=False) if belongs(p, app) and p.pid != os.getpid()]


def _alive(process: Process) -> bool:
    synchronize, limited_query, still_running = 0x100000, 0x1000, 0x102
    handle = native.kernel32.OpenProcess(synchronize | limited_query, False, process.pid)
    if not handle:
        access_denied = 5
        return ctypes.get_last_error() == access_denied
    try:
        return _started(handle) == process.start and native.kernel32.WaitForSingleObject(handle, 0) == still_running
    finally:
        native.kernel32.CloseHandle(handle)


def close(_ctx, targets: list[Process], force: bool = False, wait: float = 5) -> list[Process]:
    """Ask programs to close their windows. Returns the ones still running afterwards."""
    windows = {} if force else _windows()
    for process in targets:
        if not _alive(process):
            continue
        if force:
            terminate = 0x1
            handle = native.kernel32.OpenProcess(terminate, False, process.pid)
            if not handle:
                raise ActionError(f"{process.name} runs as administrator or another user, close it yourself first")
            native.kernel32.TerminateProcess(handle, 1)
            native.kernel32.CloseHandle(handle)
        close_message = 0x10
        for window in windows.get(process.pid, ()):
            native.user32.PostMessageW(window, close_message, 0, 0)
    end = time.monotonic() + wait
    while time.monotonic() < end and any(_alive(p) for p in targets):
        time.sleep(0.2)
    return [p for p in targets if _alive(p)]


def problem(_ctx, _op: str) -> str:
    """Why a tool cannot be used now, or an empty string."""
    return ""


class _Privilege(ctypes.Structure):
    _fields_ = [("count", w.DWORD), ("luid", w.DWORD * 2), ("attributes", w.DWORD)]


def drop_cache(_ctx) -> None:
    """Administrators only. Empties the standby list, where Windows keeps file contents."""
    token = w.HANDLE()
    adjust_and_query, enabled = 0x28, 2
    native.advapi32.OpenProcessToken(native.kernel32.GetCurrentProcess(), adjust_and_query, ctypes.byref(token))
    wanted = _Privilege(count=1, attributes=enabled)
    native.advapi32.LookupPrivilegeValueW(None, "SeProfileSingleProcessPrivilege", ctypes.byref(wanted, 4))
    native.advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)
    native.kernel32.CloseHandle(token)
    memory_lists, purge_standby = 80, ctypes.c_int(4)
    status = ctypes.WinDLL("ntdll").NtSetSystemInformation(memory_lists, ctypes.byref(purge_standby), 4)
    if status:
        raise ActionError(f"Windows refused (0x{status & 0xFFFFFFFF:08X})")

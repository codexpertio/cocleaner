"""Calls into Windows itself."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes as w
from functools import lru_cache
from pathlib import Path, PureWindowsPath

from ..core.context import ActionError

if os.name == "nt":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    version = ctypes.WinDLL("version", use_last_error=True)

    # Handles are 64 bits wide, so the types must be spelled out.
    P = ctypes.POINTER
    for function, result, arguments in (
        (kernel32.OpenProcess, w.HANDLE, (w.DWORD, w.BOOL, w.DWORD)),
        (kernel32.CloseHandle, w.BOOL, (w.HANDLE,)),
        (kernel32.GetCurrentProcess, w.HANDLE, ()),
        (kernel32.WaitForSingleObject, w.DWORD, (w.HANDLE, w.DWORD)),
        (kernel32.TerminateProcess, w.BOOL, (w.HANDLE, w.UINT)),
        (kernel32.QueryFullProcessImageNameW, w.BOOL, (w.HANDLE, w.DWORD, w.LPWSTR, P(w.DWORD))),
        (kernel32.GetProcessTimes, w.BOOL, (w.HANDLE, *[P(w.FILETIME)] * 4)),
        (kernel32.CreateToolhelp32Snapshot, w.HANDLE, (w.DWORD, w.DWORD)),
        (kernel32.Process32FirstW, w.BOOL, (w.HANDLE, ctypes.c_void_p)),
        (kernel32.Process32NextW, w.BOOL, (w.HANDLE, ctypes.c_void_p)),
        (kernel32.CreateMutexW, w.HANDLE, (ctypes.c_void_p, w.BOOL, w.LPCWSTR)),
        (kernel32.LocalFree, ctypes.c_void_p, (ctypes.c_void_p,)),
        (psapi.GetProcessMemoryInfo, w.BOOL, (w.HANDLE, ctypes.c_void_p, w.DWORD)),
        (user32.PrivateExtractIconsW, w.UINT, (
            w.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int, P(w.HICON), P(w.UINT), w.UINT, w.UINT)),
        (user32.GetIconInfo, w.BOOL, (w.HICON, ctypes.c_void_p)),
        (user32.DestroyIcon, w.BOOL, (w.HICON,)),
        (user32.GetDC, w.HDC, (w.HWND,)),
        (user32.ReleaseDC, ctypes.c_int, (w.HWND, w.HDC)),
        (user32.PostMessageW, w.BOOL, (w.HWND, w.UINT, w.WPARAM, w.LPARAM)),
        (user32.GetWindowThreadProcessId, w.DWORD, (w.HWND, P(w.DWORD))),
        (user32.IsWindowVisible, w.BOOL, (w.HWND,)),
        (user32.GetWindow, w.HWND, (w.HWND, w.UINT)),
        (gdi32.GetDIBits, ctypes.c_int, (w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT)),
        (gdi32.DeleteObject, w.BOOL, (w.HGDIOBJ,)),
        (version.GetFileVersionInfoSizeW, w.DWORD, (w.LPCWSTR, P(w.DWORD))),
        (version.GetFileVersionInfoW, w.BOOL, (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p)),
        (version.VerQueryValueW, w.BOOL, (ctypes.c_void_p, w.LPCWSTR, P(ctypes.c_void_p), P(w.UINT))),
        (advapi32.GetNamedSecurityInfoW, w.DWORD, (
            w.LPCWSTR, ctypes.c_int, w.DWORD, P(ctypes.c_void_p), *[ctypes.c_void_p] * 3, P(ctypes.c_void_p))),
        (advapi32.IsWellKnownSid, w.BOOL, (ctypes.c_void_p, ctypes.c_int)),
        (advapi32.OpenProcessToken, w.BOOL, (w.HANDLE, w.DWORD, P(w.HANDLE))),
        (advapi32.LookupPrivilegeValueW, w.BOOL, (w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p)),
        (advapi32.AdjustTokenPrivileges, w.BOOL, (
            w.HANDLE, w.BOOL, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, ctypes.c_void_p)),
    ):
        function.restype, function.argtypes = result, arguments


@lru_cache(None)
def windows_folder() -> Path:
    """Asked from Windows, because a user can change the environment variable."""
    if os.name != "nt":
        return Path("/nowhere/Windows")
    text = ctypes.create_unicode_buffer(260)
    kernel32.GetSystemWindowsDirectoryW(text, 260)
    return Path(text.value)


def system_program(name: str) -> str:
    return str(windows_folder() / "System32" / name)


def powershell(script: str, **values: str) -> str:
    """Output of a script. Values are passed as $env:CC_NAME, never as code."""
    done = subprocess.run(
        [
            system_program(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-Command",
            "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script,
        ],
        stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=900,
        env={**os.environ, **{f"CC_{k.upper()}": v for k, v in values.items()}},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )
    if done.returncode:
        lines = [line for line in done.stderr.splitlines() if line.strip()]
        raise ActionError(lines[0].strip()[:300] if lines else "Windows PowerShell failed")
    return done.stdout


def later(script: str, **values: str) -> None:
    """Start a script that goes on after this program has ended."""
    subprocess.Popen(
        [system_program(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", script],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=windows_folder(),
        env={**os.environ, **{f"CC_{k.upper()}": v for k, v in values.items()}},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def command(*words: str) -> str:
    """Command that starts this program again, packaged or from source."""
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([str(Path(sys.executable).with_name("CoCleaner.exe")), *words])
    source = str(Path(__file__).resolve().parents[2])
    code = f"import sys; sys.path.insert(0, {source!r}); from cocleaner.cli.main import main; sys.exit(main())"
    return subprocess.list2cmdline([sys.executable, "-c", code, *words])


# ---------------------------------------------------------------- starting programs


class _Execute(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR),
        ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR), ("nShow", ctypes.c_int),
        ("hInstApp", w.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", w.LPCWSTR),
        ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD), ("hIcon", w.HANDLE), ("hProcess", w.HANDLE),
    ]


class Refused(ActionError):
    """The user said no to the administrator prompt."""


def start(program: str, arguments: str, as_admin: bool = False, hidden: bool = False) -> int | None:
    """Start a program. Windows asks for approval where needed. Returns a process handle."""
    keep_handle, no_async, no_error_box = 0x40, 0x100, 0x400
    request = _Execute(
        cbSize=ctypes.sizeof(_Execute), fMask=keep_handle | no_async | no_error_box,
        lpVerb="runas" if as_admin else None, lpFile=program, lpParameters=arguments,
        lpDirectory=str(PureWindowsPath(program).parent), nShow=0 if hidden else 1,
    )
    if not shell32.ShellExecuteExW(ctypes.byref(request)):
        code = ctypes.get_last_error()
        if code == 1223:
            raise Refused("Cancelled. Nothing was changed.")
        raise ActionError(f"Windows could not start {PureWindowsPath(program).name}: {ctypes.FormatError(code)}")
    return request.hProcess


def is_admin() -> bool:
    return bool(shell32.IsUserAnAdmin())


def open_trash() -> None:
    subprocess.Popen([str(windows_folder() / "explorer.exe"), "shell:RecycleBinFolder"])


def show_in_folder(_window, path: Path) -> None:
    path = str(path).replace("/", "\\")
    subprocess.Popen(f'"{windows_folder() / "explorer.exe"}" /select,"{path}"')


# ---------------------------------------------------------------- files


def trusted_owner(path: str) -> bool:
    """True when the system or the administrators own it, so no normal user can swap it."""
    owner, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    a_file, owner_only, system_sid, admins_sid = 1, 1, 22, 26
    if advapi32.GetNamedSecurityInfoW(
        path, a_file, owner_only, ctypes.byref(owner), None, None, None, ctypes.byref(descriptor)
    ):
        return False
    try:
        return any(advapi32.IsWellKnownSid(owner, sid) for sid in (system_sid, admins_sid))
    finally:
        kernel32.LocalFree(descriptor)


@lru_cache(None)
def description(path: str) -> str:
    """The name a program gives itself, as shown in Task Manager."""
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    found, length = ctypes.c_void_p(), w.UINT()
    if not version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    if not version.VerQueryValueW(data, r"\VarFileInfo\Translation", ctypes.byref(found), ctypes.byref(length)) or length.value < 4:
        return ""
    language, page = ctypes.cast(found, ctypes.POINTER(w.WORD))[0:2]
    key = rf"\StringFileInfo\{language:04x}{page:04x}\FileDescription"
    if not version.VerQueryValueW(data, key, ctypes.byref(found), ctypes.byref(length)) or not length.value:
        return ""
    return ctypes.wstring_at(found).strip()


class _IconInfo(ctypes.Structure):
    _fields_ = [("fIcon", w.BOOL), ("x", w.DWORD), ("y", w.DWORD), ("mask", w.HBITMAP), ("color", w.HBITMAP)]


class _BitmapHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
        ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD), ("x", w.LONG),
        ("y", w.LONG), ("used", w.DWORD), ("important", w.DWORD), ("room", w.DWORD * 4),
    ]


def icon_pixels(source: str, size: int) -> bytes | None:
    """BGRA pixels of the icon in an .ico, .exe or .dll, given as "path" or "path,number"."""
    path, comma, number = source.rpartition(",")
    if not comma or not number.strip().lstrip("-").isdigit():
        path, number = source, "0"
    handle = w.HICON()
    path = os.path.expandvars(path.strip().strip('"'))
    if user32.PrivateExtractIconsW(path, int(number), size, size, ctypes.byref(handle), None, 1, 0) != 1 or not handle:
        return None
    info = _IconInfo()
    try:
        if not user32.GetIconInfo(handle, ctypes.byref(info)):
            return None
        pixels = ctypes.create_string_buffer(size * size * 4)
        header = _BitmapHeader(biSize=40, biWidth=size, biHeight=-size, biPlanes=1, biBitCount=32)
        screen = user32.GetDC(None)
        done = gdi32.GetDIBits(screen, info.color, 0, size, pixels, ctypes.byref(header), 0) if info.color else 0
        user32.ReleaseDC(None, screen)
        if done != size:
            return None
        data = bytearray(pixels.raw)
        if not any(data[3::4]):  # an old icon without transparency information
            data[3::4] = b"\xff" * (size * size)
        return bytes(data)
    finally:
        for bitmap in (info.mask, info.color):
            if bitmap:
                gdi32.DeleteObject(bitmap)
        user32.DestroyIcon(handle)

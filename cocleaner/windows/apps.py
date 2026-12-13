"""Installed apps: listing them, starting their own uninstaller, finding their data.

The registry is only read. Each app is removed by the uninstaller it came with,
the same one that Windows Settings starts.
"""

from __future__ import annotations

import ctypes
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from ..core import history
from ..core.models import Item, total_size
from ..core.safety import excluded
from ..core.sizes import measure
from . import remove
from .context import WinContext

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
GUID = re.compile(r"\{[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}")
# "App 1.2.3 (x64)", "App version 2", "App (User)" are all "App".
TAIL = re.compile(
    r"\s*(\((x64|x86|user|64-bit|32-bit|current user|[a-z]{2}-[a-z]{2}|x64 [a-z-]+)\)|\bversion\b.*"
    r"|\bv?\d+(\.\d+)+\S*|\b(x64|x86|64-bit|32-bit)\b|-)\s*$",
    re.IGNORECASE,
)
# Program names that say nothing about the app they belong to.
GENERIC = {
    "app", "application", "bin", "client", "desktop", "icon", "install", "installer", "launcher",
    "main", "msiexec", "program", "rundll32", "setup", "unins000", "uninst", "uninstall", "uninstaller", "update",
    "updater", "java", "javaw", "node", "python", "pythonw", "electron",
}
# Folders that many apps or Windows itself use. Never treated as one app's data.
SHARED = {
    "adobe", "amd", "apple", "applecomputer", "applicationdata", "apps", "cache", "cocleaner", "comms",
    "connecteddevicesplatform", "crashdumps", "d3dscache", "data", "fontcache", "google", "history", "intel",
    "local", "microsoft", "microsoftwindows", "mozilla", "nvidia", "nvidiacorporation", "packagecache",
    "packages", "peerdistrepub", "placeholdertilelogofolder", "programs", "publishers", "roaming", "squirreltemp",
    "temp", "temporaryinternetfiles", "virtualstore", "windows",
}
RUNTIME = re.compile(r"redistributable|\bruntime\b|\.net\b|webview2|\bdriver\b", re.IGNORECASE)
DATA_FOLDERS = ("AppData/Roaming", "AppData/Local", "AppData/LocalLow", "AppData/Local/Programs")


class UninstallError(Exception):
    """With a message for the user."""


def normal(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


@dataclass
class WinApp:
    key: tuple  # where it is in the registry: hive, view, name
    name: str
    version: str = ""
    publisher: str = ""
    command: str = ""
    size: int | None = None
    folder: str = ""
    names: set[str] = field(default_factory=set)
    blocked: str = ""
    note: str = ""


def base_name(name: str) -> str:
    """The app name without version and architecture."""
    while (shorter := TAIL.sub("", name)) != name and shorter:
        name = shorter
    return name


def parse(key: tuple, values: dict) -> WinApp | None:
    """One registry entry. None for updates and parts of Windows, which Settings hides too."""

    def text(name: str) -> str:
        value = values.get(name)
        return value.replace("\0", "").strip() if isinstance(value, str) else ""

    name = text("DisplayName")
    if not name or values.get("SystemComponent") == 1 or text("ParentKeyName") or text("ReleaseType"):
        return None
    app = WinApp(key, name, text("DisplayVersion"), text("Publisher"), text("UninstallString"))
    app.folder = text("InstallLocation").strip('"')
    if isinstance(values.get("EstimatedSize"), int):
        app.size = values["EstimatedSize"] * 1024
    if values.get("WindowsInstaller") == 1 and GUID.fullmatch(key[-1]):
        # The stored command often repairs the app instead of removing it.
        app.command = f"msiexec.exe /x{key[-1]}"
    if values.get("NoRemove") == 1:
        app.blocked = "Windows does not allow removing this app"
    elif not app.command:
        app.blocked = "this app has no uninstaller"
    elif RUNTIME.search(name):
        app.note = "Other apps may need this"

    found = {base_name(name)}
    if not GUID.fullmatch(key[-1]):
        found.add(re.sub(r"_is1$", "", key[-1]))
    icon = PureWindowsPath(text("DisplayIcon").split(",")[0].strip('"'))
    if icon.suffix.lower() == ".exe" and "windows" not in [p.lower() for p in icon.parts]:
        found.add(icon.stem)
    app.names = {
        n for n in map(normal, found) if len(n) >= 3 and n not in GENERIC | SHARED and n != normal(app.publisher)
    } | ({normal(base_name(name))} - GENERIC - SHARED - {""})
    return app


def installed() -> list[WinApp]:
    import winreg as reg

    places = [
        (reg.HKEY_CURRENT_USER, 0),
        (reg.HKEY_LOCAL_MACHINE, reg.KEY_WOW64_64KEY),
        (reg.HKEY_LOCAL_MACHINE, reg.KEY_WOW64_32KEY),
    ]
    apps = []
    for hive, view in places:
        try:
            parent = reg.OpenKey(hive, UNINSTALL, 0, reg.KEY_READ | view)
        except FileNotFoundError:
            continue
        with parent:
            for index in range(reg.QueryInfoKey(parent)[0]):
                try:
                    name = reg.EnumKey(parent, index)
                    with reg.OpenKey(parent, name, 0, reg.KEY_READ | view) as key:
                        values = dict(reg.EnumValue(key, i)[:2] for i in range(reg.QueryInfoKey(key)[1]))
                except OSError:
                    continue  # removed meanwhile, or not ours to read
                app = parse((hive, view, name), values)
                if app:
                    apps.append(app)
    return sorted(apps, key=lambda a: a.name.lower())


def is_installed(app: WinApp) -> bool:
    import winreg as reg

    hive, view, name = app.key
    try:
        reg.OpenKey(hive, rf"{UNINSTALL}\{name}", 0, reg.KEY_READ | view).Close()
    except FileNotFoundError:
        return False
    except OSError:
        return True  # cannot tell, so assume nothing was removed
    return True


def split_command(command: str, exists=os.path.isfile) -> tuple[str, str]:
    """Program and arguments. Paths with spaces are often stored without quotes."""
    command = os.path.expandvars(command).strip()
    if command.startswith('"'):
        program, _, arguments = command[1:].partition('"')
    else:
        ends = [m.end() for m in re.finditer(r"\.(exe|cmd|bat)(?=\s|$)", command, re.IGNORECASE)]
        end = next((e for e in ends if exists(command[:e])), ends[0] if ends else len(command))
        program, arguments = command[:end], command[end:]
    name = PureWindowsPath(program).name.lower()
    if name.removesuffix(".exe") in ("msiexec", "rundll32"):
        # Always the one from Windows, whatever folder the entry names.
        program = str(PureWindowsPath(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name.removesuffix(".exe") + ".exe"))
    elif not PureWindowsPath(program).is_absolute():
        raise UninstallError("The uninstaller of this app is not stored properly.")
    if not exists(program):
        raise UninstallError("The uninstaller of this app is missing. Reinstall the app, then uninstall it.")
    return program, arguments.strip()


class _Execute(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_uint32), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p),
    ]


def start_uninstaller(app: WinApp) -> None:
    """Open the app's uninstaller. Windows itself asks for admin rights if it needs them."""
    program, arguments = split_command(app.command)
    no_async, no_error_box, show = 0x100, 0x400, 1
    request = _Execute(
        cbSize=ctypes.sizeof(_Execute), fMask=no_async | no_error_box, lpFile=program,
        lpParameters=arguments, lpDirectory=str(PureWindowsPath(program).parent), nShow=show,
    )
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    if not shell.ShellExecuteExW(ctypes.byref(request)):
        code = ctypes.get_last_error()
        if code == 1223:
            raise UninstallError("Cancelled. Nothing was removed.")
        raise UninstallError(f"Windows could not start the uninstaller: {ctypes.FormatError(code)}")


def find_data(ctx: WinContext, app: WinApp, apps: list[WinApp]) -> list[Item]:
    """Folders in AppData named after the app. Other apps' folders come back blocked."""
    others = [a for a in apps if a.key != app.key]
    publisher = normal(app.publisher)
    found = {}
    for place in DATA_FOLDERS:
        base = ctx.home / place
        for folder in _folders(base):
            name = normal(folder.name)
            if name in app.names and name not in SHARED:
                found[folder] = {name}
                continue
            # Publisher\App, such as Google\Chrome for "Google Chrome".
            if place.endswith("Programs") or not (name == publisher or any(n.startswith(name) for n in app.names)):
                continue
            for inner in _folders(folder) if len(name) >= 2 else ():
                forms = {normal(inner.name), name + normal(inner.name)} - SHARED - GENERIC - {name}
                matching = forms if name == publisher else forms - {normal(inner.name)}
                if matching & app.names:
                    found[inner] = matching & app.names
    items = []
    for path, names in sorted(found.items()):
        item = Item(str(path), str(path.relative_to(ctx.home)), (path,), measure(path))
        owner = next((a for a in others if a.names & names or _inside(a.folder, path)), None)
        if owner:
            item.blocked = f"also used by {owner.name}"
        elif excluded(path, ctx):
            item.blocked = "on your never-touch list"
        items.append(item)
    return items


def _folders(base: Path) -> list[Path]:
    try:
        return [p for p in sorted(base.iterdir()) if p.is_dir() and not p.is_symlink() and not os.path.isjunction(p)]
    except OSError:
        return []


def _inside(folder: str, path: Path) -> bool:
    """True when another app is installed in the folder."""
    if not folder:
        return False
    inner, outer = (os.path.normcase(os.path.normpath(p)) for p in (folder, path))
    return inner == outer or inner.startswith(outer + os.sep)


def note_uninstall(ctx: WinContext, app: WinApp) -> None:
    history.record(
        ctx, {"rule": "uninstall", "title": f"Uninstalled {app.name}", "bytes": app.size or 0, "paths": [], "failed": 0}
    )


def remove_data(ctx: WinContext, app: WinApp, items: list[Item]) -> list[tuple[Item, str]]:
    """Move the folders to the Recycle Bin. Returns what stayed, and why."""
    if is_installed(app):
        raise UninstallError(f"{app.name} is still installed, so its data was kept.")
    fresh = {i.key: i for i in find_data(ctx, app, installed())}
    done, stayed = [], []
    for item in items:
        now = fresh.get(item.key)
        if now is None or now.blocked:
            stayed.append((item, now.blocked if now else "no longer there"))
            continue
        try:
            remove.check(now.paths[0], ctx, [ctx.home / p for p in DATA_FOLDERS])
            remove.recycle(now.paths[0])
            done.append(now)
        except (OSError, remove.UnsafePath) as exc:
            stayed.append((item, str(exc)))
    if done:
        history.record(
            ctx,
            {
                "rule": "uninstall", "title": f"Data of {app.name}", "method": "trash", "bytes": total_size(done),
                "paths": [str(i.paths[0]) for i in done], "failed": len(stayed),
            },
        )
    return stayed

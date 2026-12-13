"""Installed apps: listing them, starting their own uninstaller, finding their data.

The list in the registry is only read. Each app is removed by the uninstaller it
came with, the same one that Windows Settings starts. Store apps are removed by
Windows itself.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree

from ..core import history
from ..core.cleaner import Report, clean
from ..core.compat import isjunction
from ..core.context import ActionError
from ..core.models import Item, Method, Risk, Rule
from ..core.safety import excluded
from ..core.sizes import measure
from . import native, remove
from .context import WinContext
from .helper import Cancelled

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


SOURCES = {"All": "", "Desktop apps": "desktop", "Store apps": "store"}
PACKAGE = re.compile(r"[\w.-]+_[\w.]+_\w*_[\w.~-]*_[a-z0-9]{13}")
# Removing these takes away the Store, updates or security settings.
KEEP_PACKAGES = ("Microsoft.WindowsStore", "Microsoft.DesktopAppInstaller", "Microsoft.SecHealthUI", "Microsoft.StorePurchaseApp")


BROWSERS = {"googlechrome", "chromium", "mozillafirefox", "firefox", "brave", "microsoftedge", "opera", "vivaldi"}


class UninstallError(ActionError):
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
    source: str = "desktop"  # desktop, store, or data for what is left of a removed app
    icon: str = ""
    programs: set[str] = field(default_factory=set)  # full paths
    files: list[Item] = field(default_factory=list)  # always empty: uninstallers remove the programs

    @property
    def ident(self) -> str:
        return self.key[-1]

    @property
    def about(self) -> str:
        return " · ".join(t for t in (self.version, self.publisher) if t)


@dataclass
class Plan:
    packages: list[str] = field(default_factory=list)
    blocked: str = ""
    warnings: list[str] = field(default_factory=list)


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
    app.icon = text("DisplayIcon")
    icon = PureWindowsPath(app.icon.split(",")[0].strip('"'))
    if icon.suffix.lower() == ".exe" and "windows" not in [p.lower() for p in icon.parts]:
        found.add(icon.stem)
        app.programs.add(str(icon))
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


def store_apps() -> list[WinApp]:
    """Store apps with an entry in the Start menu."""
    out = native.powershell(
        "$names = @{}; Get-StartApps | ? { $_.AppID -like '*!*' } | % { $names[$_.AppID.Split('!')[0]] = $_.Name }; "
        "ConvertTo-Json -Compress @(Get-AppxPackage | ? { $names.ContainsKey($_.PackageFamilyName) -and "
        "-not $_.IsFramework -and -not $_.NonRemovable -and $_.SignatureKind -ne 'System' } | % { @{ "
        "name=$names[$_.PackageFamilyName]; full=$_.PackageFullName; id=$_.Name; version=[string]$_.Version; "
        "folder=$_.InstallLocation; family=$_.PackageFamilyName } })"
    )
    found = []
    for entry in json.loads(out or "[]"):
        app = WinApp(("store", entry["family"], entry["full"]), entry["name"], entry["version"] or "", source="store")
        app.folder = entry["folder"] or ""
        app.publisher, app.icon = _manifest(Path(app.folder)) if app.folder else ("", "")
        if entry["id"] in KEEP_PACKAGES:
            app.blocked = "Windows needs this app"
        found.append(app)
    return found


def _manifest(folder: Path) -> tuple[str, str]:
    """Publisher and picture of a Store app."""
    try:
        root = ElementTree.parse(folder / "AppxManifest.xml").getroot()
    except (OSError, ElementTree.ParseError):
        return "", ""
    properties = {e.tag.rpartition("}")[2]: (e.text or "").strip() for e in root.iterfind("{*}Properties/*")}
    publisher = properties.get("PublisherDisplayName", "")
    logo = folder / PureWindowsPath(properties.get("Logo", "")).as_posix()
    try:
        pictures = [logo, *sorted(logo.parent.glob(f"{logo.stem}.scale-*{logo.suffix}"))]
        picture = next((str(p) for p in pictures if p.is_file()), "")
    except (OSError, ValueError):
        picture = ""
    return ("" if publisher.startswith("ms-resource:") else publisher), picture


def list_apps(_ctx: WinContext) -> list[WinApp]:
    try:
        store = store_apps()
    except (ActionError, OSError, ValueError):
        store = []  # the Store can be missing or turned off
    return sorted([*installed(), *store], key=lambda a: a.name.lower())


def removed(ctx: WinContext) -> set[tuple[str, str]]:
    """Name and publisher of apps that were uninstalled: from our history and from Windows Installer."""
    gone = {
        (e["app"], str(e.get("publisher", ""))) for e in history.read(ctx)
        if e.get("rule") == "uninstall" and isinstance(e.get("app"), str)
    }
    try:
        out = native.powershell(
            "ConvertTo-Json -Compress @(Get-WinEvent -FilterHashtable @{LogName='Application'; "
            "ProviderName='MsiInstaller'; Id=1034} -ErrorAction SilentlyContinue | "
            "% { @{ name=[string]$_.Properties[0].Value; publisher=[string]$_.Properties[4].Value } })"
        )
        gone |= {(e["name"], e["publisher"]) for e in json.loads(out or "[]") if e["name"]}
    except (ActionError, OSError, ValueError):
        pass
    return gone


def is_installed(app: WinApp) -> bool:
    if app.source == "data":
        return False
    if app.source == "store":
        out = native.powershell(
            "ConvertTo-Json -Compress @(Get-AppxPackage | % PackageFamilyName)"
        )
        return app.key[1] in json.loads(out)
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
        program = str(PureWindowsPath(native.windows_folder(), "System32", name.removesuffix(".exe") + ".exe"))
    elif not PureWindowsPath(program).is_absolute():
        raise UninstallError("The uninstaller of this app is not stored properly.")
    if not exists(program):
        raise UninstallError("The uninstaller of this app is missing. Reinstall the app, then uninstall it.")
    return program, arguments.strip()


def find_data(ctx: WinContext, app: WinApp, apps: list[WinApp]) -> tuple[list[Item], list[Item]]:
    """Folders in AppData named after the app. Other apps' folders come back blocked.

    The second list, data that only might belong to it, is always empty here.
    """
    if app.source == "store":
        return [], []  # Windows removes it together with the app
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
    return items, []


def _folders(base: Path) -> list[Path]:
    try:
        return [p for p in sorted(base.iterdir()) if p.is_dir() and not p.is_symlink() and not isjunction(p)]
    except OSError:
        return []


def _inside(folder: str, path: Path) -> bool:
    """True when another app is installed in the folder."""
    if not folder:
        return False
    inner, outer = (os.path.normcase(os.path.normpath(p)) for p in (folder, path))
    return inner == outer or inner.startswith(outer + os.sep)


def sign_out_warning(_ctx: WinContext, app: WinApp, data: list[Item]) -> str:
    if not data and app.source != "store":
        return ""
    text = (
        f"This signs you out of {app.name} and deletes its saved logins and settings. "
        "Reinstalling it does not bring them back"
    )
    if app.names & BROWSERS:
        text += ". You are signed out of every website in it, and bookmarks and passwords that are not synced are lost"
    return text


def make_plan(_ctx: WinContext, app: WinApp) -> Plan:
    plan = Plan(blocked=app.blocked)
    if app.source == "store":
        plan.warnings.append("Windows deletes its settings and files permanently, not to the Recycle Bin")
    elif app.source == "desktop":
        plan.warnings.append("Its own uninstaller opens. Follow its steps; it may ask for administrator approval")
    if app.note:
        plan.warnings.append(app.note)
    return plan


def leftovers_of(app: WinApp) -> WinApp:
    """The same app after its removal, with only data to go."""
    return replace(app, source="data", blocked="", note="")


class AppFiles(Rule):
    """Data of one app, picked by the user."""

    id, title, group = "uninstall", "App data", "Uninstall"
    risk = Risk.REVIEW

    def __init__(self, app: WinApp, permanent: bool) -> None:
        self.app, self.title = app, f"Data of {app.name}"
        self.method = Method.DELETE if permanent else Method.TRASH

    def apply(self, ctx, item):
        for path in item.paths:
            remove.check(path, ctx, [ctx.home / p for p in DATA_FOLDERS])
            (remove.recycle if self.method is Method.TRASH else remove.delete)(path)


def uninstall(ctx: WinContext, app: WinApp, plan: Plan, data: list[Item], permanent: bool, _helper=None) -> Report:
    """Remove the app, then the chosen data. Data stays if the app did not go."""
    if plan.blocked:
        raise UninstallError(plan.blocked)
    if app.source == "store":
        if not PACKAGE.fullmatch(app.ident):
            raise UninstallError("This Store app has an unexpected name.")
        native.powershell("Remove-AppxPackage -Package $env:CC_PACKAGE", package=app.ident)
    elif app.source == "desktop":
        try:
            native.start(*split_command(app.command))
        except native.Refused:
            raise Cancelled("Cancelled. The app was not removed.") from None
        # Many uninstallers hand over to a copy of themselves, so waiting for the
        # process to end is not enough. The app is gone once Windows stops listing it.
        while is_installed(app):
            if ctx.cancelled():
                raise Cancelled(f"{app.name} is still installed, so its data was kept.")
            time.sleep(0.5)
        time.sleep(1.5)  # a moment for the uninstaller to delete its last files
    if is_installed(app):
        raise UninstallError(f"{app.name} is still installed, so its data was kept.")
    if app.source != "data":
        history.record(
            ctx,
            {
                "rule": "uninstall", "title": f"Uninstalled {app.name}", "method": app.source,
                "bytes": app.size or 0, "paths": [app.name], "app": app.name, "publisher": app.publisher,
            },
        )
    # A fresh look: the uninstaller may have removed some of it itself.
    fresh = {i.key: i for i in find_data(ctx, app, installed())[0]} if data else {}
    report = Report()
    rule = AppFiles(app, permanent)
    items = []
    for item in data:
        now = fresh.get(item.key)
        if now is not None and now.blocked:
            report.skipped.append((rule, item, now.blocked))
        elif now is not None:
            items.append(now)
    done = clean(ctx, [(rule, items)])
    report.done += done.done
    report.skipped += done.skipped
    return report

"""What can be cleaned on Windows.

Rules with the method SYSTEM run in the administrator helper, the rest as the user.
"""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import time
from pathlib import Path, PureWindowsPath

from ..core.compat import isjunction
from ..core.models import Item, Method, Risk, Rule
from ..core.sizes import measure
from ..core.context import ActionError
from . import apps, native, remove
from .context import WinContext

# title, folder below AppData/Local, process
CHROMIUM = {
    "chrome": ("Google Chrome", "Google/Chrome/User Data", "chrome.exe"),
    "edge": ("Microsoft Edge", "Microsoft/Edge/User Data", "msedge.exe"),
    "brave": ("Brave", "BraveSoftware/Brave-Browser/User Data", "brave.exe"),
}
# Only these. Cookies, logins and history live beside them.
CHROMIUM_CACHES = ("Cache", "Code Cache", "GPUCache")

# title, folder below the home folder
DEV_CACHES = {
    "pip": ("pip", "AppData/Local/pip/Cache"),
    "npm": ("npm", "AppData/Local/npm-cache/_cacache"),
    "yarn": ("Yarn", "AppData/Local/Yarn/Cache"),
    "composer": ("Composer", "AppData/Local/Composer"),
    "nuget": ("NuGet downloads", "AppData/Local/NuGet/v3-cache"),
    "playwright": ("Playwright browsers", "AppData/Local/ms-playwright"),
    "puppeteer": ("Puppeteer browsers", ".cache/puppeteer"),
    "node-gyp": ("node-gyp", "AppData/Local/node-gyp/Cache"),
}
WER = ("ReportArchive", "ReportQueue")
INSTALLER = re.compile(r".*\.msi|.*(setup|install).*\.exe", re.IGNORECASE)


def _real(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and not isjunction(path)


def _children(folder: Path) -> list[Path]:
    """Entries of a real folder that we may look into."""
    try:
        return sorted(folder.iterdir()) if _real(folder) else []
    except PermissionError:
        return []


def _old(path: Path, limit: float) -> bool:
    """True when nothing in it was created or changed recently."""
    pending = [path]
    try:
        while pending:
            current = pending.pop()
            st = os.lstat(current)
            # Unpacked files keep an old change time, so look at creation too.
            if max(st.st_mtime, getattr(st, "st_birthtime", 0)) > limit:
                return False
            if _real(current):
                pending.extend(current.iterdir())
    except OSError:
        return False
    return True


class WinRule(Rule):
    method = Method.DELETE

    def apply(self, ctx: WinContext, item: Item) -> None:
        for path in item.paths:
            remove.check(path, ctx, self.allowed_roots(ctx))
        for path in item.paths:
            if os.path.lexists(path):
                (remove.recycle if self.method is Method.TRASH else remove.delete)(path)


class BrowserCache(WinRule):
    id, title, group = "browser-cache", "Browser cache", "Your files"
    risk = Risk.SAFE
    effect = "You stay signed in. Pages load again"

    def allowed_roots(self, ctx):
        return [ctx.local / folder for _, folder, _ in CHROMIUM.values()] + [ctx.local / "Mozilla/Firefox/Profiles"]

    def scan(self, ctx):
        found = []
        for key, (title, folder, process) in CHROMIUM.items():
            base = ctx.local / folder
            profiles = [p for p in sorted(base.iterdir()) if _real(p)] if _real(base) else []
            found.append((key, title, process, [p / c for p in profiles for c in CHROMIUM_CACHES]))
        base = ctx.local / "Mozilla/Firefox/Profiles"
        profiles = [p for p in sorted(base.iterdir()) if _real(p)] if _real(base) else []
        found.append(("firefox", "Firefox", "firefox.exe", [p / "cache2" for p in profiles]))

        items = []
        for key, title, process, folders in found:
            paths = tuple(p for p in folders if _real(p))
            if paths:
                running = process in ctx.process_names
                items.append(
                    Item(key, title, paths, measure(*paths), blocked=f"close {title} first" if running else "")
                )
        return items


class TempFiles(WinRule):
    id, title, group = "temp-files", "Old temp files", "Your files"
    risk = Risk.SAFE
    effect = "Temp files that have not changed for a while. Files in use are skipped"

    def allowed_roots(self, ctx):
        return [ctx.local / "Temp"]

    def scan(self, ctx):
        folder = ctx.local / "Temp"
        limit = time.time() - ctx.settings.temp_days * 86400
        if not _real(folder):
            return []
        return [
            Item(p.name, p.name, (p,), measure(p)) for p in sorted(folder.iterdir()) if _old(p, limit)
        ]


class CrashDumps(WinRule):
    id, title, group = "crash-dumps", "App crash reports", "Your files"
    risk = Risk.SAFE
    effect = "Only useful to developers looking into a crash"

    def allowed_roots(self, ctx):
        return [ctx.local / "CrashDumps", *(ctx.local / "Microsoft/Windows/WER" / f for f in WER)]

    def scan(self, ctx):
        dumps, *reports = self.allowed_roots(ctx)
        found = sorted(dumps.glob("*.dmp")) if _real(dumps) else []
        found += [p for folder in reports for p in _children(folder)]
        return [Item(str(p), p.name, (p,), measure(p)) for p in found]


class DeveloperCaches(WinRule):
    id, title, group = "dev-caches", "Developer caches", "Developer caches"
    risk = Risk.REVIEW
    effect = "Tools download what they need again"

    def allowed_roots(self, ctx):
        return [(ctx.home / folder).parent for _, folder in DEV_CACHES.values()]

    def scan(self, ctx):
        paths = {key: (title, ctx.home / folder) for key, (title, folder) in DEV_CACHES.items()}
        return [Item(key, title, (p,), measure(p)) for key, (title, p) in paths.items() if _real(p)]


class Installers(WinRule):
    id, title, group = "installers", "Installer files in Downloads", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "Moved to the Recycle Bin"

    def allowed_roots(self, ctx):
        return [ctx.home / "Downloads"]

    def scan(self, ctx):
        folder = ctx.home / "Downloads"
        if not _real(folder):
            return []
        return [
            Item(p.name, p.name, (p,), measure(p))
            for p in sorted(folder.iterdir())
            if INSTALLER.fullmatch(p.name) and p.is_file() and not p.is_symlink()
        ]


class Unfinished(WinRule):
    """Things an earlier cleaning was deleting when it was closed or lost power."""

    id, title, group = "unfinished", "Interrupted cleaning", "Your files"
    risk = Risk.SAFE
    effect = "Left over from a cleaning that was cut off"

    def allowed_roots(self, ctx):
        rules = (BrowserCache, TempFiles, CrashDumps, DeveloperCaches)
        return [root for rule in rules for root in rule().allowed_roots(ctx)]

    def scan(self, ctx):
        found = set()
        for root in self.allowed_roots(ctx):
            # Browser caches sit one level deeper, inside each profile.
            for pattern in ("*.cocleaner", "*/*.cocleaner"):
                found |= {p for p in root.glob(pattern) if remove.UNFINISHED.fullmatch(p.name)}
        return [Item(str(p), p.name, (p,), measure(p)) for p in sorted(found)]


class RecycleBin(WinRule):
    id, title, group = "trash", "Recycle Bin", "Your files"  # this id is always cleaned first
    risk = Risk.REVIEW
    effect = "Files in it cannot be restored afterwards"

    def scan(self, ctx):
        size, count = remove.bin_contents()
        return [Item("bin", f"{count} deleted items", fixed_size=size)] if count else []

    def apply(self, ctx, item):
        remove.empty_bin()


class Thumbnails(WinRule):
    id, title, group = "thumbnails", "Thumbnails", "Your files"
    risk = Risk.REVIEW  # Explorer often has them open, so this one may only half work
    effect = "Thumbnails are made again when a folder is opened"

    def allowed_roots(self, ctx):
        return [ctx.local / "Microsoft/Windows/Explorer"]

    def scan(self, ctx):
        folder = ctx.local / "Microsoft/Windows/Explorer"
        found = sorted([*folder.glob("thumbcache_*.db"), *folder.glob("iconcache_*.db")])
        return [Item(p.name, p.name, (p,), measure(p)) for p in found if not p.is_symlink()]


class AppCaches(WinRule):
    """Apps built on a browser engine keep the same cache folders as a browser."""

    id, title, group = "app-caches", "Other app caches", "Your files"
    risk = Risk.REVIEW
    effect = "Apps rebuild their cache; some may download data again"

    def allowed_roots(self, ctx):
        return [ctx.roaming, ctx.local]

    def scan(self, ctx):
        items = []
        for base in self.allowed_roots(ctx):
            for folder in _children(base):
                if not _real(folder) or not (folder / "Code Cache").is_dir() or not (folder / "Local State").is_file():
                    continue
                paths = tuple(p for p in (folder / c for c in CHROMIUM_CACHES) if _real(p))
                busy = f"{folder.name}.exe".lower() in ctx.process_names
                items.append(
                    Item(str(folder), folder.name, paths, measure(*paths), blocked=f"close {folder.name} first" if busy else "")
                )
        return items


class DockerLeftovers(WinRule):
    id, title, group = "docker", "Docker leftovers", "Developer caches"
    risk = Risk.EXPERT
    effect = "Untagged images and build cache go; volumes and containers stay"

    @staticmethod
    def _docker(ctx, *words) -> str:
        program = ctx.windows.parent / "Program Files/Docker/Docker/resources/bin/docker.exe"
        if not program.is_file():
            return ""
        done = subprocess.run(
            [str(program), *words], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
            timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
        )
        if done.returncode and words[-1] == "-f":
            raise ActionError((done.stderr.strip().splitlines() or ["Docker failed"])[-1])
        return done.stdout if not done.returncode else ""

    def scan(self, ctx):
        items = []
        images = set(self._docker(ctx, "images", "-q", "--filter", "dangling=true").split())
        if images:
            items.append(Item("images", f"{len(images)} untagged image(s)"))
        out = self._docker(ctx, "system", "df", "--format", "{{.Type}}\t{{.Reclaimable}}")
        found = re.search(r"^Build Cache\t([\d.]+)([kMGT]?)B", out, re.MULTILINE)
        if found and float(found[1]) > 0:
            size = float(found[1]) * 1000 ** ["", "k", "M", "G", "T"].index(found[2])
            items.append(Item("build-cache", "build cache", fixed_size=int(size)))
        return items

    def apply(self, ctx, item):
        self._docker(ctx, "image" if item.key == "images" else "builder", "prune", "-f")


# ---------------------------------------------------------------- system, as administrator


class SystemRule(WinRule):
    group = "System"
    method = Method.SYSTEM

    def apply(self, ctx, item):
        for path in item.paths:
            remove.check(path, ctx, self.allowed_roots(ctx))
            remove.delete_as_admin(path)


class WindowsTemp(SystemRule):
    id, title = "system-temp", "Windows temp files"
    risk = Risk.REVIEW
    effect = "Old temp files of Windows and of installers"

    def allowed_roots(self, ctx):
        return [ctx.windows / "Temp"]

    def scan(self, ctx):
        # Only administrators can look inside, so the size is not known before.
        return [Item("all", "Old files in Windows\\Temp")] if _real(ctx.windows / "Temp") else []

    def apply(self, ctx, item):
        root = ctx.windows / "Temp"
        limit = time.time() - ctx.settings.temp_days * 86400
        for path in root.iterdir():
            if ctx.cancelled():
                raise ActionError("cancelled")
            if _old(path, limit):
                remove.check(path, ctx, [root])
                try:
                    remove.delete_as_admin(path)
                except OSError:
                    continue  # files in use are normal here


class WindowsUpdate(SystemRule):
    id, title = "windows-update", "Windows Update downloads"
    risk = Risk.REVIEW
    effect = "Already downloaded updates that are not installed yet are downloaded again"

    def allowed_roots(self, ctx):
        return [ctx.windows / "SoftwareDistribution/Download"]

    def scan(self, ctx):
        limit = time.time() - ctx.settings.temp_days * 86400
        found = [p for p in _children(self.allowed_roots(ctx)[0]) if _old(p, limit)]
        return [Item(p.name, p.name, (p,), measure(p)) for p in found]


class WindowsLogs(SystemRule):
    id, title = "windows-logs", "Old Windows logs"
    risk = Risk.SAFE
    effect = "Closed logs of installed updates are removed, current ones are kept"

    def allowed_roots(self, ctx):
        return [ctx.windows / "Logs/CBS"]

    def scan(self, ctx):
        folder = ctx.windows / "Logs/CBS"
        found = [p for p in _children(folder) if re.fullmatch(r"CbsPersist_\d+\.(cab|log)", p.name, re.IGNORECASE)]
        return [Item(p.name, p.name, (p,), measure(p)) for p in found]


class SystemCrashes(SystemRule):
    id, title = "crash-reports", "Windows crash reports"
    risk = Risk.SAFE
    effect = "Only useful when looking into a crash"

    def allowed_roots(self, ctx):
        reports = ctx.program_data / "Microsoft/Windows/WER"
        return [ctx.windows / "Minidump", ctx.windows / "LiveKernelReports", *(reports / f for f in WER)]

    def scan(self, ctx):
        dumps, live, *reports = self.allowed_roots(ctx)
        found = [p for folder in (dumps, live) for p in _children(folder) if p.suffix.lower() == ".dmp"]
        found += [p for folder in reports for p in _children(folder)]
        return [Item(str(p), p.name, (p,), measure(p)) for p in found]


class OldComponents(SystemRule):
    id, title = "old-components", "Replaced Windows updates"
    risk = Risk.EXPERT
    effect = "Windows removes versions that newer updates replaced. Takes several minutes"

    def scan(self, ctx):
        return [Item("all", "Component store cleanup")] if (ctx.windows / "System32/Dism.exe").is_file() else []

    def apply(self, ctx, item):
        done = subprocess.run(
            [native.system_program("Dism.exe"), "/Online", "/Cleanup-Image", "/StartComponentCleanup", "/NoRestart"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
        )
        restart_needed = 3010
        if done.returncode not in (0, restart_needed):
            lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
            raise ActionError(next((x for x in lines if x.lower().startswith("error")), f"Dism failed ({done.returncode})"))


# ---------------------------------------------------------------- leftovers


def shortcut_target(data: bytes) -> str:
    """The local path a .lnk file points to, or "" when it has none or we are not sure."""
    if len(data) < 0x4C or data[:4] != b"\x4c\0\0\0":
        return ""
    flags, at = struct.unpack_from("<I", data, 0x14)[0], 0x4C
    has_ids, has_location = flags & 1, flags & 2
    try:
        if has_ids:
            at += 2 + struct.unpack_from("<H", data, at)[0]
        if not has_location:
            return ""
        _, header, kind, _, local, _, suffix = struct.unpack_from("<7I", data, at)
        if not kind & 1:  # on a network share
            return ""

        def text(offset: int) -> str:
            return data[at + offset : data.index(b"\0", at + offset)].decode("mbcs" if os.name == "nt" else "ascii")

        if header >= 0x24:
            wide = struct.unpack_from("<I", data, at + 0x1C)[0]
            end = at + wide
            while data[end : end + 2] not in (b"\0\0", b""):
                end += 2
            return data[at + wide : end].decode("utf-16-le")
        path = text(local) + text(suffix)
        return "" if "?" in path else path  # a letter the old encoding could not store
    except (struct.error, ValueError, UnicodeDecodeError):
        return ""


class BrokenShortcuts(WinRule):
    id, title, group = "broken-launchers", "Broken shortcuts and startup entries", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "Shortcuts to missing programs go to the Recycle Bin"

    def allowed_roots(self, ctx):
        return [ctx.roaming / "Microsoft/Windows/Start Menu/Programs", ctx.home / "Desktop"]

    def apply(self, ctx, item):
        # The Desktop is otherwise a place we never touch; these are the links only.
        path = item.paths[0]
        if path.suffix.lower() != ".lnk" or not any(path.is_relative_to(r) for r in self.allowed_roots(ctx)):
            raise ActionError("not a shortcut")
        if Path(os.path.realpath(path.parent)) != path.parent:
            raise ActionError("reached through a link")
        remove.recycle(path)

    def scan(self, ctx):
        menu, desktop = self.allowed_roots(ctx)
        found = [*menu.rglob("*.lnk"), *(desktop.glob("*.lnk") if _real(desktop) else ())]
        system_drive = ctx.windows.drive.lower()
        items = []
        for path in sorted(found):
            try:
                target = shortcut_target(path.read_bytes())
            except OSError:
                continue
            # Other drives may only be unplugged. Store apps cannot be checked.
            place = PureWindowsPath(target)
            if not target or place.drive.lower() != system_drive or "windowsapps" in target.lower():
                continue
            try:
                os.stat(target)
            except FileNotFoundError:
                items.append(Item(str(path), path.stem, (path,), measure(path), note=f"missing {target}"))
            except OSError:
                continue
        return items


class OrphanedData(WinRule):
    """Only folders named after an app known to be removed, never guesses."""

    id, title, group = "orphaned-data", "Data of removed apps", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "Settings, data and saved logins of apps you removed go to the Recycle Bin"
    signs_out = True

    def allowed_roots(self, ctx):
        return [ctx.home / f for f in apps.DATA_FOLDERS]

    def scan(self, ctx):
        present = apps.installed()
        items = {}
        for name, publisher in apps.removed(ctx):
            app = apps.parse((0, 0, name), {"DisplayName": name, "Publisher": publisher, "UninstallString": "-"})
            if not app or any(app.names & other.names for other in present):
                continue  # installed again, or another app with the same name
            for item in apps.find_data(ctx, app, present)[0]:
                item.note = f"left by {name}"
                items.setdefault(item.key, item)
        return list(items.values())


class StoreLeftovers(WinRule):
    id, title, group = "store-leftovers", "Data of removed Store apps", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "Data of removed Store apps goes to the Recycle Bin, including saved logins"
    signs_out = True
    # Microsoft's own packages come and go with Windows updates.
    MICROSOFT = ("8wekyb3d8bbwe", "cw5n1h2txyewy")

    def allowed_roots(self, ctx):
        return [ctx.local / "Packages"]

    def scan(self, ctx):
        folders = [
            p for p in _children(ctx.local / "Packages")
            if re.fullmatch(r"[\w.-]+_[a-z0-9]{13}", p.name) and not p.name.endswith(self.MICROSOFT) and _real(p)
        ]
        if not folders:
            return []
        found = json.loads(native.powershell("ConvertTo-Json -Compress @(Get-AppxPackage | % PackageFamilyName)") or "[]")
        if not found:
            raise ActionError("Windows did not list the Store apps")
        present = {name.lower() for name in found}
        return [Item(p.name, p.name.rpartition("_")[0], (p,), measure(p)) for p in folders if p.name.lower() not in present]


RULES = (
    WindowsTemp, WindowsUpdate, WindowsLogs, SystemCrashes, OldComponents,
    BrokenShortcuts, OrphanedData, StoreLeftovers, Installers,
    Unfinished, BrowserCache, TempFiles, CrashDumps, RecycleBin, Thumbnails, AppCaches,
    DeveloperCaches, DockerLeftovers,
)


def all_rules() -> list[Rule]:
    return [rule() for rule in RULES]

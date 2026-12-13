"""What can be cleaned on Windows. Nothing here needs admin rights."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from ..core.models import Item, Method, Risk, Rule
from ..core.sizes import measure
from . import remove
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
INSTALLER = re.compile(r".*\.msi|.*(setup|install).*\.exe", re.IGNORECASE)


def _real(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and not os.path.isjunction(path)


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
            Item(p.name, p.name, (p,), measure(p)) for p in sorted(folder.iterdir()) if self._old(p, limit)
        ]

    @staticmethod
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


class CrashDumps(WinRule):
    id, title, group = "crash-dumps", "App crash dumps", "Your files"
    risk = Risk.SAFE
    effect = "Only useful to developers looking into a crash"

    def allowed_roots(self, ctx):
        return [ctx.local / "CrashDumps"]

    def scan(self, ctx):
        folder = ctx.local / "CrashDumps"
        return [Item(p.name, p.name, (p,), measure(p)) for p in sorted(folder.glob("*.dmp"))] if _real(folder) else []


class DeveloperCaches(WinRule):
    id, title, group = "dev-caches", "Developer caches", "Developer"
    risk = Risk.REVIEW
    effect = "Tools download what they need again"

    def allowed_roots(self, ctx):
        return [(ctx.home / folder).parent for _, folder in DEV_CACHES.values()]

    def scan(self, ctx):
        paths = {key: (title, ctx.home / folder) for key, (title, folder) in DEV_CACHES.items()}
        return [Item(key, title, (p,), measure(p)) for key, (title, p) in paths.items() if _real(p)]


class Installers(WinRule):
    id, title, group = "installers", "Installers in Downloads", "Your files"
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


RULES = (Unfinished, BrowserCache, TempFiles, CrashDumps, RecycleBin, Installers, DeveloperCaches)


def all_rules() -> list[Rule]:
    return [rule() for rule in RULES]

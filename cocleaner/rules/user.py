"""Rules for the user's own files. None of these need root."""

from __future__ import annotations

from pathlib import Path

from ..core.context import Context
from ..core.models import Item, Method, Risk, Rule
from ..core.sizes import measure

# name: (title, cache folders below home, process names)
BROWSERS = {
    "chrome": ("Google Chrome", (".cache/google-chrome",), {"chrome"}),
    "chromium": (
        "Chromium",
        (".cache/chromium", "snap/chromium/common/.cache"),
        {"chrome", "chromium"},
    ),
    "firefox": (
        "Firefox",
        (".cache/mozilla/firefox", "snap/firefox/common/.cache"),
        {"firefox", "firefox-bin"},
    ),
    "brave": ("Brave", (".cache/BraveSoftware",), {"brave"}),
}

DEV_CACHES = {
    "pip": ("pip", ".cache/pip", "pip downloads packages again when needed"),
    "npm": ("npm", ".npm/_cacache", "npm downloads packages again when needed"),
    "yarn": ("Yarn", ".cache/yarn", "Yarn downloads packages again when needed"),
    "composer": ("Composer", ".cache/composer", "Composer downloads packages again"),
    "playwright": ("Playwright", ".cache/ms-playwright", "run 'playwright install' again"),
    "puppeteer": ("Puppeteer", ".cache/puppeteer", "browsers are downloaded again"),
    "node-gyp": ("node-gyp", ".cache/node-gyp", "headers are downloaded again"),
}


def _item(ctx: Context, path: Path, label: str, key: str | None = None, note: str = "") -> Item:
    return Item(
        key=key or path.name,
        label=label,
        paths=(path,),
        usage=measure(path),
        note=note,
        blocked="in use by a running program" if ctx.in_use(path) else "",
    )


def _children(folder: Path) -> list[Path]:
    """Entries of a real folder. A symlinked folder is never listed."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    return sorted(folder.iterdir())


class Thumbnails(Rule):
    id, title, group = "thumbnails", "Thumbnails", "Your files"
    risk, method = Risk.SAFE, Method.DELETE
    effect = "thumbnails are made again when a folder is opened"

    def allowed_roots(self, ctx):
        return [ctx.home / ".cache/thumbnails"]

    def scan(self, ctx):
        return [_item(ctx, p, p.name) for p in _children(ctx.home / ".cache/thumbnails")]


class Trash(Rule):
    id, title, group = "trash", "Trash", "Your files"
    risk, method = Risk.REVIEW, Method.DELETE
    effect = "trashed files cannot be restored"

    def allowed_roots(self, ctx):
        return [ctx.home / ".local/share/Trash"]

    def scan(self, ctx):
        trash = ctx.home / ".local/share/Trash"
        items = []
        for path in _children(trash / "files"):
            paths = (path, trash / "info" / f"{path.name}.trashinfo")
            items.append(Item(path.name, path.name, paths, measure(*paths)))
        return items


class BrowserCache(Rule):
    id, title, group = "browser-cache", "Browser cache", "Your files"
    risk, method = Risk.SAFE, Method.DELETE
    effect = "pages load from the network again; you stay signed in, history stays"

    def allowed_roots(self, ctx):
        # The parent of each cache folder, so the folder itself can go.
        return [(ctx.home / f).parent for _, folders, _ in BROWSERS.values() for f in folders]

    def scan(self, ctx):
        items = []
        for name, (title, folders, processes) in BROWSERS.items():
            paths = tuple(
                p for p in (ctx.home / f for f in folders) if p.is_dir() and not p.is_symlink()
            )
            if not paths:
                continue
            running = processes & ctx.process_names
            items.append(
                Item(
                    name,
                    title,
                    paths,
                    measure(*paths),
                    blocked=f"close {title} first" if running else "",
                )
            )
        return items


class DeveloperCaches(Rule):
    id, title, group = "dev-caches", "Developer caches", "Developer caches"
    risk, method = Risk.REVIEW, Method.DELETE
    effect = "tools download what they need again"

    def allowed_roots(self, ctx):
        return [(ctx.home / folder).parent for _, folder, _ in DEV_CACHES.values()]

    def scan(self, ctx):
        items = []
        for name, (title, folder, note) in DEV_CACHES.items():
            path = ctx.home / folder
            if path.is_dir() and not path.is_symlink():
                items.append(_item(ctx, path, title, key=name, note=note))
        return items


class AppCaches(Rule):
    id, title, group = "app-caches", "Other app caches", "Your files"
    risk, method = Risk.REVIEW, Method.DELETE
    effect = "apps rebuild their cache; some may sign you out or download data again"
    signs_out = True

    def allowed_roots(self, ctx):
        return [ctx.home / ".cache"]

    def scan(self, ctx):
        cache = ctx.home / ".cache"
        claimed = [f for _, folders, _ in BROWSERS.values() for f in folders]
        claimed += [folder for _, folder, _ in DEV_CACHES.values()]
        claimed.append(".cache/thumbnails")
        handled = {Path(f).parts[1] for f in claimed if f.startswith(".cache/")}
        return [_item(ctx, p, p.name) for p in _children(cache) if p.name not in handled]


USER_RULES = (Thumbnails, Trash, BrowserCache, DeveloperCaches, AppCaches)

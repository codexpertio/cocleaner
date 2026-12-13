"""System rules. The root helper scans again and applies them."""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import time
from pathlib import Path

from ..core.context import ActionError
from ..core.models import Item, Risk, Rule
from ..core.sizes import measure

# Sockets and locks of the running desktop and services.
TEMP_SKIP = (".*-unix", ".X*-lock",
             "systemd-private-*", "snap-private-tmp")


def _file_item(path, label=None) -> Item:
    return Item(str(path), label or path.name, (path,), measure(path))


def simulate_purge(ctx, names: list[str]) -> list[str]:
    """Every package APT would remove, without removing anything."""
    out = ctx.run(["apt-get", "-s", "-o", "APT::Get::AutomaticRemove=false", "purge", "--", *names])
    if out is None:
        raise ActionError("APT cannot work out this removal")
    return re.findall(r"^(?:Remv|Purg) (\S+)", out, re.MULTILINE)


def purge_packages(ctx, names: list[str], approved: list[str]) -> None:
    """Purge packages, but only if nothing beyond the approved list would go."""
    extra = sorted(set(simulate_purge(ctx, names)) - set(approved))
    if extra:
        raise ActionError(f"would also remove {', '.join(extra)}")
    ctx.act(["apt-get", "-y", "-o", "APT::Get::AutomaticRemove=false", "purge", "--", *names])


class AptCache(Rule):
    id, title, group = "apt-cache", "APT package cache", "System"
    risk = Risk.SAFE
    effect = "packages are downloaded again if reinstalled"

    def allowed_roots(self, ctx):
        return [ctx.sys("/var/cache/apt/archives")]

    def scan(self, ctx):
        archives = ctx.sys("/var/cache/apt/archives")
        return [_file_item(p) for p in sorted(archives.glob("*.deb"))]


class UnusedPackages(Rule):
    id, title, group = "unused-packages", "Unused packages", "System"
    risk = Risk.REVIEW
    effect = "packages nothing depends on any more are purged"

    def scan(self, ctx):
        out = ctx.run(["apt-get", "-s", "autoremove"]) or ""
        names = re.findall(r"^Remv (\S+)", out, re.MULTILINE)
        return [
            Item(n, n, fixed_size=ctx.package(n)[1]) for n in names
        ]

    def apply_all(self, ctx, items):
        names = [i.key for i in items]
        if ctx.cancelled():
            return {n: "cancelled" for n in names}
        try:
            purge_packages(ctx, names, names)
        except ActionError as exc:
            return {n: str(exc) for n in names}
        return {}


class OldSnaps(Rule):
    id, title, group = "old-snaps", "Old snap revisions", "System"
    risk = Risk.SAFE
    effect = "you can no longer roll back to these revisions"

    def scan(self, ctx):
        items = []
        for line in (ctx.run(["snap", "list", "--all"]) or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 6 and "disabled" in parts[-1].split(","):
                name, revision = parts[0], parts[2]
                path = ctx.sys(f"/var/lib/snapd/snaps/{name}_{revision}.snap")
                items.append(
                    Item(f"{name}:{revision}", f"{name} (revision {revision})", (path,), measure(path))
                )
        return items

    def apply(self, ctx, item):
        name, revision = item.key.split(":")
        ctx.act(["snap", "remove", name, f"--revision={revision}"])


class SnapCache(Rule):
    id, title, group = "snap-cache", "Snap download cache", "System"
    risk = Risk.REVIEW
    effect = "only files not shared with installed snaps free space"

    def allowed_roots(self, ctx):
        return [ctx.sys("/var/lib/snapd/cache")]

    def scan(self, ctx):
        cache = ctx.sys("/var/lib/snapd/cache")
        if not cache.is_dir():
            return []
        return [_file_item(p) for p in sorted(cache.iterdir())]


class JournalLogs(Rule):
    id, title, group = "journal", "Journal logs", "System"
    risk = Risk.SAFE
    effect = "older system log entries are removed, recent ones are kept"

    def scan(self, ctx):
        out = ctx.run(["journalctl", "--disk-usage"]) or ""
        found = re.search(r"take up ([\d.]+)\s*([BKMGT])", out)
        if not found:
            return []
        used = int(float(found[1]) * 1024 ** "BKMGT".index(found[2]))
        keep = ctx.settings.journal_mb
        extra = used - keep * 1024**2
        return [Item("journal", f"journal beyond {keep} MB", fixed_size=extra)] if extra > 0 else []

    def apply(self, ctx, item):
        ctx.act(["journalctl", "--rotate", f"--vacuum-size={ctx.settings.journal_mb}M"])


class RotatedLogs(Rule):
    id, title, group = "rotated-logs", "Rotated logs", "System"
    risk = Risk.SAFE
    effect = "old compressed logs are removed"

    def allowed_roots(self, ctx):
        return [ctx.sys("/var/log")]

    def scan(self, ctx):
        items = []
        for folder, _, files in os.walk(ctx.sys("/var/log")):
            for name in sorted(files):
                if name.endswith((".gz", ".1")):
                    items.append(_file_item(Path(folder) / name))
        return items


class TempFiles(Rule):
    id, title, group = "temp-files", "Old temp files", "System"
    risk = Risk.REVIEW  # /var/tmp is meant to survive reboots and may hold work
    effect = "files that are old and not in use are removed"

    def allowed_roots(self, ctx):
        return [ctx.sys("/tmp"), ctx.sys("/var/tmp")]

    def scan(self, ctx):
        limit = time.time() - ctx.settings.temp_days * 86400
        items = []
        for base in ("/tmp", "/var/tmp"):
            folder = ctx.sys(base)
            if not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                if any(fnmatch.fnmatch(path.name, skip) for skip in TEMP_SKIP):
                    continue
                try:
                    if not self._stale(path, limit) or ctx.in_use(path):
                        continue
                except OSError:  # unreadable or just gone: leave it alone
                    continue
                items.append(_file_item(path, str(path)))
        return items

    @staticmethod
    def _stale(path, limit) -> bool:
        """True when nothing inside changed recently and nothing is a socket."""
        pending = [path]
        while pending:
            current = pending.pop()
            st = os.lstat(current)
            # Unpacked files keep an old change date, so look at the other dates too.
            # Reading a folder, as this scan does, updates its access time: ignore that one.
            used = 0 if stat.S_ISDIR(st.st_mode) else st.st_atime
            if max(st.st_mtime, st.st_ctime, used) > limit or stat.S_ISSOCK(st.st_mode):
                return False
            if stat.S_ISDIR(st.st_mode):
                pending.extend(current.iterdir())
        return True


class CrashReports(Rule):
    id, title, group = "crash-reports", "Crash reports", "System"
    risk = Risk.SAFE
    effect = "old crash reports are removed"

    def allowed_roots(self, ctx):
        return [ctx.sys("/var/crash")]

    def scan(self, ctx):
        folder = ctx.sys("/var/crash")
        return [_file_item(p) for p in sorted(folder.iterdir())] if folder.is_dir() else []


class DockerLeftovers(Rule):
    id, title, group = "docker", "Docker leftovers", "Developer caches"
    risk = Risk.EXPERT
    effect = "untagged images and build cache go; volumes and containers stay"

    def scan(self, ctx):
        items = []
        images = (ctx.run(["docker", "images", "-q", "-f", "dangling=true"]) or "").split()
        if images:
            items.append(Item("images", f"{len(set(images))} untagged image(s)"))
        out = ctx.run(["docker", "system", "df", "--format", "{{.Type}}\t{{.Reclaimable}}"]) or ""
        found = re.search(r"^Build Cache\t([\d.]+)([kMGT]?)B", out, re.MULTILINE)
        if found and float(found[1]) > 0:
            size = float(found[1]) * 1000 ** ["", "k", "M", "G", "T"].index(found[2])
            items.append(Item("build-cache", "build cache", fixed_size=int(size)))
        return items

    def apply(self, ctx, item):
        ctx.act(["docker", "image" if item.key == "images" else "builder", "prune", "-f"])


SYSTEM_RULES = (
    AptCache,
    UnusedPackages,
    OldSnaps,
    SnapCache,
    JournalLogs,
    RotatedLogs,
    TempFiles,
    CrashReports,
    DockerLeftovers,
)

"""Residual files from installed and removed apps."""

from __future__ import annotations

import gzip
import os
import re
import shutil
from pathlib import Path

from ..apps.names import SHARED, exec_program, normal, read_launcher, variants
from ..core.context import Context
from ..core.models import Item, Method, Risk, Rule
from ..core.sizes import measure

STANDARD_PATH = (
    "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin",
    "/usr/games", "/usr/local/games", "/snap/bin",
)
INSTALLER_SUFFIXES = (".deb", ".appimage", ".run")


def _old_kernels(ctx: Context) -> dict[str, Path]:
    """Module folders whose package was removed. Hand-built kernels are not listed."""
    modules = ctx.sys("/usr/lib/modules")
    found = {}
    for path in sorted(modules.iterdir()) if modules.is_dir() else ():
        version = path.name
        package = f"linux-modules-{version}"
        # Image, headers or extra modules still installed means it is in use.
        wanted = any(
            name.startswith("linux-") and name.endswith(f"-{version}") and status != "rc"
            for name, (status, _) in ctx.packages.items()
        )
        if version != ctx.kernel and not wanted and ctx.package(package)[0] == "rc":
            found[package] = path
    return found


class OldKernelFolders(Rule):
    id, title, group = "old-kernels", "Old kernel module folders", "Leftovers"
    risk = Risk.REVIEW
    effect = "files of removed kernels are purged"

    def scan(self, ctx):
        return [
            Item(package, path.name, (path,), measure(path), note=f"left by {package}")
            for package, path in _old_kernels(ctx).items()
        ]

    def allowed_roots(self, ctx):
        return [ctx.sys("/usr/lib/modules")]

    exempt_roots = allowed_roots

    def apply(self, ctx, item):
        ctx.act(["dpkg", "--purge", item.key])
        # dpkg leaves files it did not install, such as the module index.
        if item.paths[0].exists() and ctx.run(["dpkg-query", "-S", str(item.paths[0])]) is None:
            super().apply(ctx, item)


class PackageLeftovers(Rule):
    id, title, group = "package-leftovers", "Config of removed packages", "Leftovers"
    risk = Risk.REVIEW
    effect = "settings of removed packages are purged"

    def scan(self, ctx):
        from ..apps import purge_warning

        kernels = _old_kernels(ctx)
        return [
            Item(name, name, note=purge_warning(ctx, name))
            for name, (status, _) in sorted(ctx.packages.items())
            if status == "rc" and name not in kernels
        ]

    def apply(self, ctx, item):
        ctx.act(["dpkg", "--purge", item.key])


def _program_exists(ctx: Context, program: str) -> bool:
    if os.path.isabs(program):
        return ctx.sys(program).exists()
    folders = [str(ctx.sys(p)) for p in STANDARD_PATH]
    folders += [str(ctx.home / ".local/bin"), str(ctx.home / "bin"), ctx.search_path]
    return shutil.which(program, path=os.pathsep.join(folders)) is not None


class BrokenLaunchers(Rule):
    id, title, group = "broken-launchers", "Broken launchers and autostart", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "menu and autostart entries for missing programs are trashed"
    FOLDERS = (".local/share/applications", ".config/autostart")

    def allowed_roots(self, ctx):
        return [ctx.home / f for f in self.FOLDERS]

    def scan(self, ctx):
        items = []
        for folder in self.allowed_roots(ctx):
            for path in sorted(folder.glob("*.desktop")):
                program = exec_program(read_launcher(path).get("Exec", ""))
                if program and not _program_exists(ctx, program):
                    items.append(
                        Item(str(path), path.name, (path,), measure(path), note=f"missing {program}")
                    )
        return items


class BrokenServices(Rule):
    id, title, group = "broken-services", "Broken service links", "Leftovers"
    risk = Risk.EXPERT
    effect = "systemd links that point to nothing are removed"

    def allowed_roots(self, ctx):
        return [ctx.sys("/etc/systemd/system")]

    exempt_roots = allowed_roots

    def apply_all(self, ctx, items):
        errors = super().apply_all(ctx, items)
        ctx.run(["systemctl", "daemon-reload"])
        return errors

    def scan(self, ctx):
        items = []
        for folder, folders, files in os.walk(ctx.sys("/etc/systemd/system")):
            for name in sorted(folders + files):
                path = Path(folder) / name
                if not path.is_symlink():
                    continue
                target = os.readlink(path)
                full = ctx.sys(target) if os.path.isabs(target) else path.parent / target
                if not full.exists():
                    label = str(path.relative_to(ctx.sys("/etc/systemd/system")))
                    items.append(Item(str(path), label, (path,), measure(path), note=f"-> {target}"))
        return items


class SnapLeftovers(Rule):
    id, title, group = "snap-leftovers", "Data of removed snaps", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "data of removed snaps is trashed, including saved logins"
    signs_out = True

    def allowed_roots(self, ctx):
        return [ctx.home / "snap"]

    def scan(self, ctx):
        folder = ctx.home / "snap"
        out = ctx.run(["snap", "list"])
        if out is None or folder.is_symlink() or not folder.is_dir():
            return []  # without the list, everything would look removed
        installed = {line.split()[0] for line in out.splitlines()[1:] if line.strip()}
        return [
            Item(p.name, p.name, (p,), measure(p))
            for p in sorted(folder.iterdir())
            if p.is_dir() and not p.is_symlink() and p.name not in installed | {"bin", "common"}
        ]


class InstallerFiles(Rule):
    id, title, group = "installers", "Installer files in Downloads", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "downloaded installers are moved to Trash"

    def allowed_roots(self, ctx):
        return [ctx.home / "Downloads"]

    def scan(self, ctx):
        folder = ctx.home / "Downloads"
        if folder.is_symlink() or not folder.is_dir():
            return []
        return [
            Item(
                p.name,
                p.name,
                (p,),
                measure(p),
                blocked="in use by a running program" if ctx.in_use(p) else "",
            )
            for p in sorted(folder.iterdir())
            if p.suffix.lower() in INSTALLER_SUFFIXES and p.is_file() and not p.is_symlink()
        ]


def _removed_packages(ctx: Context) -> set[str]:
    """Packages dpkg knows or logged as removed, and that are not back."""
    gone = {name for name, (status, _) in ctx.packages.items() if status == "rc"}
    for log in sorted(ctx.sys("/var/log").glob("dpkg.log*")):
        opener = gzip.open if log.suffix == ".gz" else open
        try:
            with opener(log, "rt", errors="replace") as text:
                gone |= set(re.findall(r"^\S+ \S+ (?:remove|purge) (\S+)", text.read(), re.MULTILINE))
        except (OSError, EOFError):
            continue
    return {name.split(":")[0] for name in gone}


class OrphanedData(Rule):
    """Only folders named after an app known to be removed, never guesses."""

    id, title, group = "orphaned-data", "Data of removed apps", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "settings, data and saved logins of apps you removed go to Trash"
    signs_out = True
    FOLDERS = (".config", ".local/share", ".local/state")

    def allowed_roots(self, ctx):
        return [ctx.home / f for f in self.FOLDERS]

    def scan(self, ctx):
        present: set[str] = set()
        for name, (status, _) in ctx.packages.items():
            if status != "rc":
                present |= variants(name)
        for line in (ctx.run(["snap", "list"]) or "").splitlines()[1:]:
            present |= variants(line.split()[0])
        for line in (ctx.run(["flatpak", "list", "--app", "--columns=application"]) or "").splitlines():
            present |= variants(line, line.split(".")[-1])
        gone = {v: name for name in _removed_packages(ctx) for v in variants(name)}
        items = []
        for folder in self.allowed_roots(ctx):
            if folder.is_symlink() or not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                name = normal(path.name)
                if name not in gone or name in present or name in SHARED:
                    continue
                if _program_exists(ctx, path.name) or _program_exists(ctx, gone[name]):
                    continue  # installed again some other way
                label = f"~/{path.relative_to(ctx.home)}"
                busy = "in use by a running program" if ctx.in_use(path) else ""
                items.append(
                    Item(str(path), label, (path,), measure(path), blocked=busy, note=f"left by {gone[name]}")
                )
        return items


class FlatpakLeftovers(Rule):
    id, title, group = "flatpak-leftovers", "Data of removed Flatpaks", "Leftovers"
    risk, method = Risk.REVIEW, Method.TRASH
    effect = "data of removed Flatpak apps is trashed, including saved logins"
    signs_out = True

    def allowed_roots(self, ctx):
        return [ctx.home / ".var/app"]

    def scan(self, ctx):
        folder = ctx.home / ".var/app"
        out = ctx.run(["flatpak", "list", "--columns=application"])
        if out is None or folder.is_symlink() or not folder.is_dir():
            return []
        installed = set(out.split())
        return [
            Item(p.name, p.name, (p,), measure(p))
            for p in sorted(folder.iterdir())
            if p.is_dir() and not p.is_symlink() and p.name not in installed
        ]


class OptFolders(Rule):
    id, title, group = "opt-folders", "Unowned folders in /opt", "Leftovers"
    risk = Risk.EXPERT
    effect = "programs no package, launcher or service refers to are deleted; check each one"

    def allowed_roots(self, ctx):
        return [ctx.sys("/opt")]

    def scan(self, ctx):
        folder = ctx.sys("/opt")
        items = []
        mentions = self._mentions(ctx)
        for path in sorted(folder.iterdir()) if folder.is_dir() else ():
            if path.is_symlink() or not path.is_dir():
                continue
            if ctx.run(["dpkg-query", "-S", str(path)]) or ctx.in_use(path):
                continue
            if f"/opt/{path.name}" in mentions:
                continue
            items.append(Item(path.name, f"/opt/{path.name}", (path,), measure(path)))
        return items

    @staticmethod
    def _mentions(ctx) -> str:
        """Text of everything that could start a program from /opt."""
        places = [
            "usr/share/applications/*", "usr/local/share/applications/*", "etc/systemd/system/**/*.service",
            "home/*/.local/share/applications/*", "root/.local/share/applications/*",
            "home/*/.config/systemd/user/*.service", "etc/cron.d/*", "etc/environment",
            "etc/profile.d/*", "home/*/.bashrc", "home/*/.profile", "home/*/.zshrc", "root/.bashrc",
            "root/.profile", "root/.zshrc",
        ]
        found = []
        for place in places:
            try:
                files = list(ctx.root.glob(place))
            except OSError:
                continue
            for file in files:
                try:
                    found.append(file.read_text(errors="replace").replace("\\ ", " ").replace("\\s", " "))
                except OSError:
                    continue
        for folder in ("usr/local/bin", "usr/bin"):
            for link in ctx.root.glob(f"{folder}/*"):
                if link.is_symlink():
                    found.append(os.readlink(link))
        return "\n".join(found)


class UnusedSources(Rule):
    id, title, group = "apt-sources", "Unused APT sources", "Leftovers"
    risk = Risk.EXPERT
    effect = "the source is renamed to .disabled, which you can undo"

    def scan(self, ctx):
        folder = ctx.sys("/etc/apt/sources.list.d")
        lists = ctx.sys("/var/lib/apt/lists")
        installed = {n.split(":")[0] for n, (status, _) in ctx.packages.items() if status != "rc"}
        items = []
        for path in sorted(folder.glob("*")) if folder.is_dir() else ():
            if path.suffix not in (".list", ".sources") or path.name.startswith("ubuntu."):
                continue
            offered = self._offered(path, lists)
            # No downloaded index means we cannot tell, so it is not listed.
            if offered and not offered & installed:
                items.append(Item(path.name, path.name, (path,), note="nothing installed from it", fixed_size=0))
        return items

    @staticmethod
    def _offered(path: Path, lists: Path) -> set[str]:
        lines = [l for l in path.read_text(errors="replace").splitlines() if not l.lstrip().startswith("#")]
        names: set[str] = set()
        for uri in re.findall(r"https?://([^\s\]]+)", "\n".join(lines)):
            prefix = uri.rstrip("/").replace("_", "%5f").replace("/", "_")
            for index in lists.glob("*_Packages"):
                if index.name.startswith(prefix + "_"):
                    names |= set(re.findall(r"^Package: (\S+)", index.read_text(errors="replace"), re.MULTILINE))
        return names

    def apply(self, ctx, item):
        path = item.paths[0]
        os.rename(path, path.with_name(path.name + ".disabled"))


LEFTOVER_RULES = (
    OldKernelFolders,
    PackageLeftovers,
    BrokenServices,
    SnapLeftovers,
    BrokenLaunchers,
    InstallerFiles,
    OrphanedData,
    FlatpakLeftovers,
    OptFolders,
    UnusedSources,
)

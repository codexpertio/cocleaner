"""Installed apps, what belongs to them, and how to remove both."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..core.cleaner import Helper, Report, clean
from ..core.context import ActionError, Context
from ..core import history
from ..core.models import Item, Method, Risk, Rule
from ..core.safety import excluded
from ..core.sizes import measure
from ..rules.system import purge_packages, simulate_purge
from .names import GENERIC, SHARED, exec_program, normal, read_launcher, variants

PACKAGE_NAME = re.compile(r"[a-z0-9][a-z0-9+.-]+(:[a-z0-9]+)?")
SNAP_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
FLATPAK_ID = re.compile(r"[A-Za-z_][\w-]*(\.[\w-]+)+")

# Removing any of these breaks the desktop, the system or this app.
PROTECTED = {
    "apt", "bash", "dbus", "dpkg", "gdm3", "gnome-control-center", "gnome-session",
    "gnome-session-bin", "gnome-shell", "grub-common", "init", "libc6", "login", "mutter-common",
    "nautilus", "netplan.io", "network-manager", "pkexec", "polkitd", "python3", "snapd", "sudo", "systemd",
    "systemd-sysv", "cocleaner", "ubuntu-desktop", "ubuntu-desktop-minimal", "ubuntu-minimal",
    "ubuntu-session", "ubuntu-standard", "xorg", "xserver-xorg", "xwayland",
}
PROTECTED_SNAPS = re.compile(r"snapd|bare|core\d*|snapd-desktop-integration")
APPIMAGE_FOLDERS = ("Applications", "AppImages", "Desktop", "Downloads", ".local/bin", "bin")
DATA_FOLDERS = (
    ".config", ".cache", ".local/share", ".local/state", ".config/autostart", ".config/systemd/user",
)


# As named in the window.
SOURCES = {"All": "", "APT": "apt", "Snap": "snap", "Flatpak": "flatpak", "AppImage": "appimage", "Manual": "manual"}


@dataclass
class App:
    source: str  # apt, snap, flatpak, appimage or manual
    ident: str  # package name, snap name, flatpak id or file
    name: str
    version: str = ""
    size: int | None = None
    icon: str = ""
    names: set[str] = field(default_factory=set)  # normalised, for matching data
    programs: set[str] = field(default_factory=set)  # process names
    folder: str = ""  # where its programs live, if it has its own folder
    files: list[Item] = field(default_factory=list)  # removed by us, not by a package tool
    user_install: bool = False  # flatpak only

    @property
    def about(self) -> str:
        source = next(name for name, value in SOURCES.items() if value == self.source)
        return f"{source} {self.version}".strip()

    @property
    def needs_root(self) -> bool:
        return self.source in ("apt", "snap") or (self.source == "flatpak" and not self.user_install)


@dataclass
class Plan:
    packages: list[str] = field(default_factory=list)
    blocked: str = ""
    warnings: list[str] = field(default_factory=list)


class AppFiles(Rule):
    """Files and data of one app, picked by the user."""

    id, title, group = "uninstall", "App data", "Uninstall"
    risk = Risk.REVIEW

    def __init__(self, name: str, permanent: bool) -> None:
        self.title = f"Data of {name}"
        self.method = Method.DELETE if permanent else Method.TRASH

    def allowed_roots(self, ctx):
        return [ctx.home]


# ---------------------------------------------------------------- listing


def list_apps(ctx: Context) -> list[App]:
    apps = _apt_apps(ctx) + _snap_apps(ctx) + _flatpak_apps(ctx) + _appimages(ctx) + _manual(ctx)
    return sorted(apps, key=lambda a: a.name.lower())


def _visible(keys: dict[str, str]) -> bool:
    return keys.get("NoDisplay") != "true" and keys.get("Hidden") != "true" and "Exec" in keys


def _describe(ctx: Context, app: App, launcher: Path, keys: dict[str, str]) -> None:
    """Add what a launcher tells about the app."""
    program = exec_program(keys.get("Exec", "")) or ""
    base = Path(program).name
    app.names |= variants(launcher.stem, launcher.stem.split(".")[-1], base, keys.get("StartupWMClass", ""))
    if base and base not in GENERIC:
        app.programs.add(base)
        full = ctx.sys(program if os.path.isabs(program) else f"/usr/bin/{program}")
        real = Path(os.path.realpath(full))
        app.programs.add(real.name)
        own = ("/opt", "/usr/lib", "/usr/share")
        if not app.folder and any(real.parent != ctx.sys(p) and real.is_relative_to(ctx.sys(p)) for p in own):
            # Skip multiarch folders, which many packages share.
            if "linux-gnu" not in real.parent.name:
                app.folder = str(real.parent)


def _apt_apps(ctx: Context) -> list[App]:
    folder = ctx.sys("/usr/share/applications")
    launchers = {p: read_launcher(p) for p in sorted(folder.glob("*.desktop"))}
    launchers = {p: k for p, k in launchers.items() if _visible(k)}
    if not launchers:
        return []
    owners = {str(path): "" for path in launchers}
    out = ctx.run(["dpkg-query", "-S", str(folder / "*.desktop")]) or ""
    for line in out.splitlines():
        package, _, path = line.partition(": ")
        if path in owners and "," not in package:
            owners[path] = package
    versions = {}
    for line in (ctx.run(["dpkg-query", "-W", "-f=${Package}\t${Version}\n"]) or "").splitlines():
        package, _, version = line.partition("\t")
        versions[package] = version

    apps: dict[str, App] = {}
    # Launchers named after their package come first: they give the app its name.
    own = lambda p: bool(variants(p.stem, p.stem.split(".")[-1]) & variants(owners[str(p)]))
    for path in sorted(launchers, key=lambda p: (not own(p), "settings" in p.stem.lower())):
        keys, package = launchers[path], owners[str(path)]
        if not package:
            continue
        app = apps.get(package)
        if app is None:
            app = apps[package] = App(
                "apt", package, keys.get("Name", package), versions.get(package.split(":")[0], ""),
                ctx.package(package)[1], keys.get("Icon", ""), variants(package),
            )
        _describe(ctx, app, path, keys)
    return list(apps.values())


def _snap_apps(ctx: Context) -> list[App]:
    apps = []
    for line in (ctx.run(["snap", "list"]) or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 6 or PROTECTED_SNAPS.fullmatch(parts[0]):
            continue
        name, version, revision = parts[:3]
        launchers = sorted(ctx.sys("/var/lib/snapd/desktop/applications").glob(f"{name}_*.desktop"))
        visible = [(p, k) for p, k in ((p, read_launcher(p)) for p in launchers) if _visible(k)]
        if not visible:
            continue  # bases, themes and other snaps without an app
        path = ctx.sys(f"/var/lib/snapd/snaps/{name}_{revision}.snap")
        size = path.lstat().st_size if path.exists() else None
        keys = visible[0][1]
        app = App("snap", name, keys.get("Name", name), version, size, keys.get("Icon", ""), variants(name))
        app.folder = str(ctx.sys(f"/snap/{name}"))
        apps.append(app)
    return apps


def _flatpak_apps(ctx: Context) -> list[App]:
    out = ctx.run(["flatpak", "list", "--app", "--columns=application,name,version,installation"]) or ""
    apps = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 4 or not FLATPAK_ID.fullmatch(parts[0]):
            continue
        ident, name, version, where = parts
        app = App("flatpak", ident, name or ident, version, None, ident, variants(ident))
        app.user_install = where.strip() == "user"
        apps.append(app)
    return apps


def _appimages(ctx: Context) -> list[App]:
    apps = []
    for folder in APPIMAGE_FOLDERS:
        base = ctx.home / folder
        if base.is_symlink() or not base.is_dir():
            continue
        for path in sorted(base.iterdir()):
            if path.suffix.lower() != ".appimage" or path.is_symlink() or not path.is_file():
                continue
            # "Tool-1.2.3-x86_64.AppImage" is the app "Tool".
            name = re.split(r"[-_. ]v?\d", path.stem)[0] or path.stem
            item = Item(str(path), path.name, (path,), measure(path))
            app = App("appimage", str(path), name, "", item.size, "", variants(name), {path.name})
            app.files.append(item)
            for launcher in sorted((ctx.home / ".local/share/applications").glob("*.desktop")):
                if exec_program(read_launcher(launcher).get("Exec", "")) == str(path):
                    app.files.append(Item(str(launcher), launcher.name, (launcher,), measure(launcher)))
            apps.append(app)
    return apps


def _manual(ctx: Context) -> list[App]:
    """Launchers in the home folder for programs no package tool manages."""
    apps = []
    for path in sorted((ctx.home / ".local/share/applications").glob("*.desktop")):
        keys = read_launcher(path)
        program = exec_program(keys.get("Exec", "")) or ""
        if not _visible(keys) or not os.path.isabs(program) or program.lower().endswith(".appimage"):
            continue
        real = Path(os.path.realpath(ctx.sys(program)))
        in_home = Path(program).is_relative_to(ctx.home)
        if in_home:
            real = Path(os.path.realpath(program))
        elif not real.is_relative_to(ctx.sys("/opt")) or ctx.run(["dpkg-query", "-S", str(real)]):
            continue  # a shortcut to a packaged program, such as a web app
        if not real.exists():
            continue  # reported as a broken launcher instead
        app = App("manual", str(path), keys.get("Name", path.stem), "", None, keys.get("Icon", ""))
        _describe(ctx, app, path, keys)
        app.files.append(Item(str(path), path.name, (path,), measure(path)))
        app.folder = str(real.parent) if not in_home or real.parent.parent != ctx.home else ""
        apps.append(app)
    return apps


# ---------------------------------------------------------------- app data


def find_data(ctx: Context, app: App, apps: list[App]) -> tuple[list[Item], list[Item]]:
    """Data that certainly belongs to the app, and data that might."""
    sure, maybe = [], []
    others = [a for a in apps if a is not app]
    own_names = {normal(n) for n in (app.ident.split(":")[0], *app.programs)}
    seen = {p for item in app.files for p in item.paths}
    if app.source == "flatpak":
        path = ctx.home / ".var/app" / app.ident
        if path.is_dir() and not path.is_symlink():
            sure.append(Item(str(path), _short(ctx, path), (path,), measure(path)))
            seen.add(path)

    places = [(ctx.home, True)] + [(ctx.home / f, False) for f in DATA_FOLDERS]
    for folder, dotted in places:
        if folder.is_symlink() or not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path in seen or (dotted and not path.name.startswith(".")):
                continue
            stem = path.stem if path.suffix in (".desktop", ".service", ".timer") else path.name
            name = normal(stem)
            if len(name) < 3 or name in SHARED or name == "cocleaner":
                continue
            exact = name in app.names
            # ~/.name may belong to a command line tool that shares the app's name,
            # so there only the full package or program name counts as proof.
            sure_name = exact and (not dotted or name in own_names)
            if not exact and not any(_similar(name, own) for own in app.names):
                continue
            item = Item(str(path), _short(ctx, path), (path,), measure(path))
            owner = next((a for a in others if name in a.names), None)
            if owner:
                if not exact:
                    continue  # it is simply another app's folder
                item.blocked = f"also used by {owner.name}"
            elif excluded(path, ctx):
                item.blocked = "on your never-touch list"
            (sure if sure_name else maybe).append(item)
    return sure, maybe


def sign_out_warning(ctx: Context, app: App, data: list[Item]) -> str:
    """Logins live with an app's settings, not in its cache."""
    harmless = [ctx.home / f for f in (".cache", ".config/autostart", ".config/systemd")]
    kept = [p for i in data for p in i.paths if not any(p.is_relative_to(h) for h in harmless)]
    if not kept and app.source != "snap":
        return ""
    text = (
        f"This signs you out of {app.name} and deletes its saved logins and settings. "
        "Reinstalling it does not bring them back"
    )
    if app.names & {"googlechrome", "chromium", "firefox", "bravebrowser", "brave", "microsoftedge", "opera", "vivaldi"}:
        text += ". You are signed out of every website in it, and bookmarks and passwords that are not synced are lost"
    return text


def _similar(folder: str, name: str) -> bool:
    short, long = sorted((folder, name), key=len)
    return len(short) >= 5 and long.startswith(short)


def _short(ctx: Context, path: Path) -> str:
    return f"~/{path.relative_to(ctx.home)}"


# ---------------------------------------------------------------- removal


def _vital(ctx: Context) -> set[str]:
    out = ctx.run(["dpkg-query", "-W", "-f=${Package}\t${Essential}\t${Priority}\n"]) or ""
    rows = [line.split("\t") for line in out.splitlines()]
    return PROTECTED | {r[0] for r in rows if len(r) == 3 and (r[1] == "yes" or r[2] == "required")}


def purge_warning(ctx: Context, package: str) -> str:
    """Purge scripts of databases and servers may delete data outside the home."""
    info = ctx.sys("/var/lib/dpkg/info")
    for name in (package, f"{package}:{ctx.arch}"):
        try:
            script = (info / f"{name}.postrm").read_text(errors="replace")
        except OSError:
            continue
        found = re.findall(r"(?:/var/lib|/srv)/[\w.+-]+", script)
        ours = {f for f in found if f.split("/")[-1] not in ("dpkg", "systemd", "update-rc.d", "apt", "dbus")}
        if ours:
            return f"may also delete {', '.join(sorted(ours))}"
    return ""


def make_plan(ctx: Context, app: App) -> Plan:
    plan = Plan()
    if app.source == "apt":
        try:
            plan.packages = simulate_purge(ctx, [app.ident])
        except ActionError as exc:
            plan.blocked = str(exc)
            return plan
        vital = sorted({p.split(":")[0] for p in [app.ident, *plan.packages]} & _vital(ctx))
        if vital:
            plan.blocked = f"Ubuntu needs {', '.join(vital)}, which would be removed too"
        for package in plan.packages:
            warning = purge_warning(ctx, package)
            if warning:
                plan.warnings.append(f"{package} {warning}")
    elif app.source == "snap":
        plan.warnings.append(f"Its settings and files in ~/snap/{app.ident} are deleted permanently, not trashed")
    elif app.source == "manual" and app.folder:
        plan.warnings.append(f"Only the launcher is removed. The program stays in {app.folder}")
    return plan


def leftovers_of(app: App) -> App:
    """The same app after its removal, with only data to go."""
    return App("manual", app.ident, app.name, names=app.names, icon=app.icon)


def remove_package(ctx: Context, source: str, name: str, approved: list[str]) -> None:
    """Runs as root, so it trusts nothing it is given."""
    if source == "apt":
        if not PACKAGE_NAME.fullmatch(name) or ctx.package(name)[0] != "ii":
            raise ActionError(f"not an installed package: {name}")
        going = simulate_purge(ctx, [name])
        vital = sorted({p.split(":")[0] for p in [name, *going]} & _vital(ctx))
        if vital:
            raise ActionError(f"Ubuntu needs {', '.join(vital)}")
        purge_packages(ctx, [name], approved)
    elif source == "snap":
        if not SNAP_NAME.fullmatch(name) or PROTECTED_SNAPS.fullmatch(name):
            raise ActionError(f"cannot remove this snap: {name}")
        ctx.act(["snap", "remove", "--purge", name])
    elif source == "flatpak":
        if not FLATPAK_ID.fullmatch(name):
            raise ActionError(f"not a Flatpak id: {name}")
        ctx.act(["flatpak", "uninstall", "--system", "-y", "--noninteractive", name])
    else:
        raise ActionError(f"unknown source: {source}")


def uninstall(
    ctx: Context, app: App, plan: Plan, data: list[Item], permanent: bool, helper: Helper
) -> Report:
    """Remove the app, then the chosen data. Data stays if the app could not go."""
    if plan.blocked:
        raise ActionError(plan.blocked)
    if app.needs_root:
        action = {"type": "uninstall", "source": app.source, "name": app.ident, "packages": plan.packages}
        error = helper([action]).get(("uninstall", app.ident), "no answer from the helper")
        if error:
            raise ActionError(error)
    elif app.source == "flatpak":
        ctx.act(["flatpak", "uninstall", "--user", "-y", "--noninteractive", app.ident])
    if app.source in ("apt", "snap", "flatpak"):
        history.record(
            ctx,
            {
                "rule": "uninstall",
                "title": f"Uninstalled {app.name}",
                "method": app.source,
                "bytes": app.size or 0,
                "paths": plan.packages or [app.ident],
            },
        )
    return clean(ctx, [(AppFiles(app.name, permanent), [*app.files, *data])])

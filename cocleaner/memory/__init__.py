"""What uses RAM, and ways to give some back."""

from __future__ import annotations

import os
import re
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..apps.names import GENERIC
from ..core.context import ActionError, Context, target_uid

# Closing these ends the session or breaks it.
KEEP = re.compile(
    r"(gnome-shell|gnome-session|gnome-keyring|Xorg|Xwayland|mutter|gdm|systemd|dbus|pipewire|"
    r"wireplumber|pulseaudio|xdg-|gvfs|ibus|gsd-|at-spi|ssh-agent|gpg-agent|polkit|snapd|goa-|"
    r"evolution-|tracker|localsearch|nautilus-desktop|bash|zsh|fish|sh$|sudo|su$|login|cocleaner).*"
)


# title, text, operation, question
TOOLS = (
    (
        "Clear swap", "Moves swapped data back into memory", "clear-swap",
        "The system may be slow until this is done.",
    ),
    (
        "Drop file cache", "Frees cached files. Does not speed up the system", "drop-cache",
        "Apps may be slower for a while, because files are read from disk again.",
    ),
)
ABOUT = "Ubuntu keeps recent files in spare memory, so look at what is available"


@dataclass(frozen=True)
class Process:
    pid: int
    start: str  # start time, so a reused pid is never mistaken for this process
    parent: int
    uid: int
    name: str
    exe: str
    scope: bool  # started as an app, not as a service
    memory: int


@dataclass
class Group:
    name: str
    processes: list[Process] = field(default_factory=list)
    closable: bool = False
    known: bool = False  # an installed app with a launcher

    @property
    def memory(self) -> int:
        return sum(p.memory for p in self.processes)

    @property
    def locked(self) -> str:
        """Why it cannot be closed here."""
        if self.closable:
            return ""
        other_user = self.known and any(p.uid != target_uid() for p in self.processes)
        return "Runs as another user" if other_user else "System"


def _stat(proc: Path) -> tuple[int, str]:
    """Parent pid and start time."""
    fields = (proc / "stat").read_text(errors="replace").rpartition(")")[2].split()
    return int(fields[1]), fields[19]


def _memory(proc: Path) -> int:
    """PSS where allowed, so shared memory is counted once. Else resident size."""
    try:
        found = re.search(r"^Pss:\s+(\d+)", (proc / "smaps_rollup").read_text(), re.MULTILINE)
        if found:
            return int(found[1]) * 1024
    except OSError:
        pass
    try:
        return int((proc / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, IndexError, ValueError):
        return 0


def processes(ctx: Context, sizes: bool = True) -> list[Process]:
    found = []
    base = ctx.sys("/proc")
    for proc in base.iterdir() if base.is_dir() else ():
        if not proc.name.isdigit():
            continue
        try:
            parent, start = _stat(proc)
            name = (proc / "comm").read_text().strip()
            uid = proc.stat().st_uid
            cgroup = (proc / "cgroup").read_text().strip()
        except (OSError, ValueError, IndexError):
            continue  # it ended while we were looking
        try:
            exe = os.readlink(proc / "exe").removesuffix(" (deleted)")
        except OSError:
            exe = ""
        memory = _memory(proc) if sizes else 0
        found.append(Process(int(proc.name), start, parent, uid, name, exe, cgroup.endswith(".scope"), memory))
    return found


def group(found: list[Process], uid: int, apps=()) -> list[Group]:
    """Processes grouped by program, biggest first."""
    groups: dict[str, Group] = {}
    for process in found:
        if not process.memory:
            continue  # kernel threads
        app = next((a for a in apps if belongs(process, a)), None)
        base = Path(process.exe).name
        plain = re.sub(r"[\d.]+$", "", base)
        key = app.name if app else (process.name if not plain or plain in GENERIC else base)
        groups.setdefault(key, Group(key, known=app is not None)).processes.append(process)
    for entry in groups.values():
        entry.closable = entry.known and uid != 0 and all(
            p.uid == uid and p.scope and not KEEP.match(p.name) and p.pid != os.getpid()
            for p in entry.processes
        )
    return sorted(groups.values(), key=lambda g: g.memory, reverse=True)


def belongs(process: Process, app) -> bool:
    if app.folder and process.exe.startswith(app.folder + "/"):
        return True
    return bool(app.programs & {process.name, Path(process.exe).name} - GENERIC)


def running(ctx: Context, app) -> list[Process]:
    return [p for p in processes(ctx, sizes=False) if belongs(p, app)]


def _alive(ctx: Context, process: Process) -> bool:
    try:
        proc = ctx.sys(f"/proc/{process.pid}")
        state = (proc / "stat").read_text(errors="replace").rpartition(")")[2].split()[0]
        return _stat(proc)[1] == process.start and state != "Z"
    except (OSError, IndexError, ValueError):
        return False


def close(ctx: Context, targets: list[Process], force: bool = False, wait: float = 5) -> list[Process]:
    """Ask processes to quit. Returns the ones still running afterwards."""
    pids = {p.pid for p in targets}
    # Asking the top process lets the app shut its own children down cleanly.
    chosen = targets if force else [p for p in targets if p.parent not in pids]
    for process in chosen:
        if _alive(ctx, process):
            try:
                os.kill(process.pid, signal.SIGKILL if force else signal.SIGTERM)
            except ProcessLookupError:
                pass
            except PermissionError:
                raise ActionError(f"{process.name} runs as another user, close it yourself first") from None
    end = time.monotonic() + wait
    while time.monotonic() < end and any(_alive(ctx, p) for p in targets):
        time.sleep(0.2)
    return [p for p in targets if _alive(ctx, p)]


def totals(ctx: Context) -> dict[str, int]:
    """Bytes: total, available, swap_total, swap_free."""
    text = ctx.sys("/proc/meminfo").read_text()
    values = {k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s+(\d+) kB", text, re.MULTILINE)}
    return {
        "total": values.get("MemTotal", 0),
        "available": values.get("MemAvailable", 0),
        "swap_total": values.get("SwapTotal", 0),
        "swap_free": values.get("SwapFree", 0),
    }


def problem(ctx: Context, op: str) -> str:
    """Why a tool cannot be used now, or an empty string."""
    return swap_problem(ctx) if op == "clear-swap" else ""


def swap_problem(ctx: Context) -> str:
    """Why swap cannot be cleared now, or an empty string."""
    now = totals(ctx)
    used = now["swap_total"] - now["swap_free"]
    if not used:
        return "swap is empty"
    if now["available"] < used * 1.5 + 512 * 1024**2:
        return "not enough available memory to hold what is in swap"
    return ""


def clear_swap(ctx: Context) -> None:
    """Root only. Moves swapped memory back to RAM, then turns swap on again."""
    problem = swap_problem(ctx)
    if problem:
        raise ActionError(problem)
    for line in ctx.sys("/proc/swaps").read_text().splitlines()[1:]:
        fields = line.split()
        device = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[0])
        ctx.act(["swapoff", device])
        # Negative priorities are the kernel's own choice and cannot be set.
        priority = ["-p", fields[4]] if int(fields[4]) >= 0 else []
        ctx.act(["swapon", *priority, device])


def drop_cache(ctx: Context) -> None:
    """Root only."""
    os.sync()
    ctx.sys("/proc/sys/vm/drop_caches").write_text("3\n")

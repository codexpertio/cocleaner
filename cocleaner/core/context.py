"""Where to look and how to ask the system. Tests swap all of it out."""

from __future__ import annotations

import os
import subprocess
from functools import cached_property
from pathlib import Path
from typing import Callable

from .settings import Settings

try:
    import pwd
except ImportError:  # Windows, which has its own context
    pwd = None

Runner = Callable[[list[str]], "str | None"]


class ActionError(Exception):
    """A command that changes the system failed."""


def run_action(args: list[str]) -> None:
    """Run a command that changes the system. Raises ActionError on failure."""
    env = {**os.environ, "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "l"}
    try:
        done = subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
            env=env, check=False,
        )
    except OSError as exc:
        raise ActionError(str(exc)) from exc
    if done.returncode != 0:
        text = (done.stderr or done.stdout).strip()
        if "Could not get lock" in text or "is locked by another process" in text:
            raise ActionError("software update is running, try again when it finishes")
        lines = text.splitlines()
        raise ActionError(lines[-1] if lines else f"{args[0]} failed ({done.returncode})")


def run_command(args: list[str]) -> str | None:
    """Run a read-only system command. None means it is missing or failed."""
    try:
        done = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def target_uid() -> int:
    """The real user's id, even when started through sudo or pkexec."""
    if os.geteuid() == 0:
        for name in ("PKEXEC_UID", "SUDO_UID"):
            value = os.environ.get(name, "")
            if value.isdigit():
                return int(value)
    return os.getuid()


class Context:
    def __init__(
        self,
        home: Path | None = None,
        root: Path = Path("/"),
        run: Runner = run_command,
        kernel: str | None = None,
        search_path: str | None = None,
        settings: Settings | None = None,
        act: Callable[[list[str]], None] = run_action,
    ) -> None:
        if home is None:
            home = Path(pwd.getpwuid(target_uid()).pw_dir)
        # Resolved once here, so any later symlink below them is detectable.
        self.home = Path(os.path.realpath(home))
        self.root = Path(os.path.realpath(root))
        self.run = run
        self.act = act
        self.settings = settings or Settings.load(self.home)
        self.cancelled: Callable[[], bool] = lambda: False
        self.kernel = kernel or os.uname().release
        self.search_path = os.environ.get("PATH", "") if search_path is None else search_path

    def sys(self, path: str) -> Path:
        """A system path, relative to the (possibly fake) root."""
        return self.root / path.lstrip("/")

    @cached_property
    def packages(self) -> dict[str, tuple[str, int]]:
        """Package name to (dpkg status, installed size in bytes)."""
        out = self.run(
            ["dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${binary:Package}\t${Installed-Size}\n"]
        )
        found = {}
        for line in (out or "").splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                size = int(parts[2]) * 1024 if parts[2].isdigit() else 0
                found[parts[1]] = (parts[0].strip(), size)
        return found

    def package(self, name: str) -> tuple[str, int]:
        """Status and size, whether or not dpkg lists the name with an architecture."""
        return self.packages.get(name) or self.packages.get(f"{name}:{self.arch}") or ("", 0)

    @cached_property
    def arch(self) -> str:
        return (self.run(["dpkg", "--print-architecture"]) or "").strip()

    @cached_property
    def _processes(self) -> tuple[frozenset[str], frozenset[str]]:
        names: set[str] = set()
        paths: set[str] = set()
        proc = self.sys("/proc")
        for entry in proc.iterdir() if proc.is_dir() else ():
            if not entry.name.isdigit() or entry.name == str(os.getpid()):
                continue
            try:
                names.add((entry / "comm").read_text().strip())
            except OSError:
                continue
            links = [entry / "exe", entry / "cwd"]
            try:
                links += list((entry / "fd").iterdir())
            except OSError:
                pass
            for link in links:
                try:
                    paths.add(os.readlink(link))
                except OSError:
                    pass
        return frozenset(names), frozenset(paths)

    @property
    def process_names(self) -> frozenset[str]:
        return self._processes[0]

    def in_use(self, path: Path) -> bool:
        """True when a running process has the path, or something in it, open."""
        exact = str(path)
        prefix = exact + os.sep
        return any(p == exact or p.startswith(prefix) for p in self._processes[1])

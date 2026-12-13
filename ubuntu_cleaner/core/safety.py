"""The last check before anything is removed."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .context import Context


class UnsafePath(Exception):
    pass


def _never_remove(ctx: Context) -> list[Path]:
    """Neither these folders nor anything containing them may be removed."""
    home = ctx.home
    system = ["/", "/etc", "/usr", "/boot", "/home", "/root", "/var", "/tmp", "/var/tmp"]
    personal = [
        ".cache", ".config", ".config/autostart", ".config/systemd", ".config/systemd/user",
        ".local", ".local/bin", ".local/share", ".local/share/applications", ".local/state",
        "Desktop", "Downloads", "Public", "Templates", "snap", ".var", ".var/app",
    ]
    return [ctx.sys(p) for p in system] + [home] + [home / p for p in personal]


def _never_touch(ctx: Context) -> list[Path]:
    """Nothing inside these may be removed."""
    private = [
        "Documents",
        "Pictures",
        "Music",
        "Videos",
        ".ssh",
        ".gnupg",
        ".local/share/keyrings",
    ]
    return [ctx.home / p for p in private] + [ctx.sys(p) for p in ("/etc", "/usr", "/boot")]


def mount_points(ctx: Context) -> list[Path]:
    try:
        lines = ctx.sys("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return []
    unescape = lambda s: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)
    return [Path(unescape(line.split()[4])) for line in lines if len(line.split()) > 4]


def excluded(path: Path, ctx: Context) -> bool:
    """True when the path is, contains or is inside a folder the user excluded."""
    keep = [Path(p) for p in ctx.settings.exclude]
    return any(path.is_relative_to(k) or k.is_relative_to(path) for k in keep)


def check_removable(
    path: Path, ctx: Context, allowed: list[Path], exempt: list[Path] | None = None
) -> None:
    """Raise UnsafePath unless removing the path is allowed."""
    if not path.is_absolute() or ".." in path.parts:
        raise UnsafePath(f"not a clean absolute path: {path}")
    # The path itself may be a symlink (the link is removed, not its target),
    # but nothing above it may be one.
    if os.path.realpath(path.parent) != str(path.parent):
        raise UnsafePath(f"reached through a symlink: {path}")
    if not any(path != base and path.is_relative_to(base) for base in allowed):
        raise UnsafePath(f"outside the folders of this rule: {path}")
    if any(keep.is_relative_to(path) for keep in _never_remove(ctx)):
        raise UnsafePath(f"protected folder: {path}")
    if any(path.is_relative_to(private) for private in _never_touch(ctx)):
        if not any(path != base and path.is_relative_to(base) for base in exempt or []):
            raise UnsafePath(f"inside a protected folder: {path}")
    if excluded(path, ctx):
        raise UnsafePath(f"on your never-touch list: {path}")
    if any(mount.is_relative_to(path) for mount in mount_points(ctx)):
        raise UnsafePath(f"a disk is mounted there: {path}")

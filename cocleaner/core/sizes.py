"""Disk usage that only counts space that removal would really free."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from .compat import isjunction


@dataclass
class Usage:
    """Blocks used by a set of files, aware of hard links.

    A file with several links is counted only once every link to it is part
    of the set. Removing fewer than all links frees nothing.
    """

    plain: dict[tuple[int, int], int] = field(default_factory=dict)
    linked: dict[tuple[int, int], tuple[int, int, set[str]]] = field(default_factory=dict)
    unreadable: int = 0

    def add(self, path: str, st: os.stat_result) -> None:
        inode = (st.st_dev, st.st_ino)
        size = st.st_size if os.name == "nt" else st.st_blocks * 512
        if stat.S_ISDIR(st.st_mode) or st.st_nlink <= 1:
            self.plain[inode] = size
        else:
            paths = self.linked.setdefault(inode, (size, st.st_nlink, set()))[2]
            paths.add(path)

    def merge(self, other: "Usage") -> None:
        self.plain.update(other.plain)
        for inode, (size, links, paths) in other.linked.items():
            self.linked.setdefault(inode, (size, links, set()))[2].update(paths)
        self.unreadable += other.unreadable

    @property
    def reclaimable(self) -> int:
        shared = sum(size for size, links, paths in self.linked.values() if len(paths) >= links)
        return sum(self.plain.values()) + shared


def extended(path: str) -> str:
    """Windows refuses paths over 260 characters unless they are written this way."""
    if os.name != "nt":
        return path
    path = path.replace("/", "\\")  # Python uses / when started from Git Bash
    return path if path.startswith("\\\\") else "\\\\?\\" + path


def measure(*paths: Path) -> Usage:
    """Measure files and folders without following symlinks or leaving the disk."""
    usage = Usage()
    for top in (extended(str(p)) for p in paths):
        try:
            st = os.lstat(top)
        except FileNotFoundError:
            continue
        except OSError:
            usage.unreadable += 1
            continue
        usage.add(top, st)
        if stat.S_ISDIR(st.st_mode) and not isjunction(top):
            _walk(top, st.st_dev, usage)
    return usage


def _walk(folder: str, device: int, usage: Usage) -> None:
    pending = [folder]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        # entry.stat() leaves out inode and links on Windows.
                        st = os.lstat(entry.path) if os.name == "nt" else entry.stat(follow_symlinks=False)
                    except OSError:
                        usage.unreadable += 1
                        continue
                    if st.st_dev != device:
                        continue
                    usage.add(entry.path, st)
                    if stat.S_ISDIR(st.st_mode) and not isjunction(entry.path):
                        pending.append(entry.path)
        except OSError:
            usage.unreadable += 1


def human(size: int | None) -> str:
    if size is None:
        return "?"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"

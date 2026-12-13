"""The only code that removes files."""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from .compat import rmtree_at
from .context import Context
from .safety import check_removable


@contextmanager
def open_folder(path: Path):
    """Open a folder step by step, refusing symlinks.

    Work through the returned descriptor cannot be redirected by someone
    swapping a parent folder for a symlink after the safety check.
    """
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            deeper = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = deeper
        yield fd
    finally:
        os.close(fd)


def remove_paths(
    ctx: Context, paths, allowed: list[Path], exempt: list[Path] | None = None, trash: bool = False
) -> None:
    for path in paths:  # check everything before touching anything
        check_removable(path, ctx, allowed, exempt)
    for path in paths:
        if not os.path.lexists(path):
            continue
        if trash:
            move_to_trash(ctx, path)
        else:
            _delete(path)


def _delete(path: Path) -> None:
    with open_folder(path.parent) as folder:
        if stat.S_ISDIR(os.stat(path.name, dir_fd=folder, follow_symlinks=False).st_mode):
            rmtree_at(path.name, folder)
        else:
            os.unlink(path.name, dir_fd=folder)


def move_to_trash(ctx: Context, path: Path) -> None:
    """Freedesktop trash, so the file manager can restore it."""
    trash = ctx.home / ".local/share/Trash"
    files, info = trash / "files", trash / "info"
    files.mkdir(parents=True, exist_ok=True, mode=0o700)
    info.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.lstat(path).st_dev != os.lstat(files).st_dev:
        raise OSError(f"on a different disk from the Trash: {path}")

    name, number = path.name, 1
    while True:
        record = info / f"{name}.trashinfo"
        if not os.path.lexists(files / name):
            try:
                handle = record.open("x", encoding="utf-8")
                break
            except FileExistsError:
                pass
        number += 1
        name = f"{path.name}.{number}"
    with handle:
        stamp = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        handle.write(f"[Trash Info]\nPath={quote(str(path))}\nDeletionDate={stamp}\n")
    try:
        os.rename(path, files / name)
    except OSError:
        record.unlink()
        raise

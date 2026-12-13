"""The only Windows code that removes files."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import stat
import sys
import uuid
from pathlib import Path

from ..core.compat import isjunction
from ..core.safety import UnsafePath, excluded
from ..core.sizes import extended
from . import native
from .context import WinContext

# Names given to things while they are being deleted.
UNFINISHED = re.compile(r".*\.[0-9a-f]{8}\.cocleaner")

# Neither these folders nor anything containing them may be removed.
KEEP = (
    "AppData", "AppData/Local", "AppData/LocalLow", "AppData/Roaming", "AppData/Local/Temp",
    "AppData/Local/Microsoft", "AppData/Roaming/Microsoft", "AppData/Local/Packages", "AppData/Local/Programs", "Downloads",
)
# Nothing inside these may be removed.
PRIVATE = ("Desktop", "Documents", "Pictures", "Music", "Videos", "OneDrive", ".ssh", ".gnupg")


def check(path: Path, ctx: WinContext, allowed: list[Path]) -> None:
    """Raise UnsafePath unless removing the path is allowed."""
    if not path.is_absolute() or ".." in path.parts:
        raise UnsafePath(f"not a clean absolute path: {path}")
    # Also catches junctions, which point somewhere else like symlinks do.
    if Path(os.path.realpath(path.parent)) != path.parent:
        raise UnsafePath(f"reached through a link: {path}")
    if not any(path != base and path.is_relative_to(base) for base in allowed):
        raise UnsafePath(f"outside the folders of this rule: {path}")
    if any(keep.is_relative_to(path) for keep in [ctx.home, *(ctx.home / k for k in KEEP)]):
        raise UnsafePath(f"protected folder: {path}")
    if any(path.is_relative_to(ctx.home / p) for p in PRIVATE):
        raise UnsafePath(f"inside a protected folder: {path}")
    if excluded(path, ctx):
        raise UnsafePath(f"on your never-touch list: {path}")


# The name changed in Python 3.12, which the Windows app has.
ON_ERROR = "onexc" if sys.version_info >= (3, 12) else "onerror"


def _writable_again(function, path, _error) -> None:
    """Windows refuses to delete read-only files until the flag is cleared."""
    os.chmod(path, stat.S_IWRITE)
    function(path)


def delete(path: Path) -> None:
    """Delete a file or folder, or leave it whole if a program is using it."""
    # Windows will not rename something that is open, which makes this a check too.
    aside = path.with_name(f"{path.name[:100]}.{uuid.uuid4().hex[:8]}.cocleaner")
    try:
        os.rename(path, aside)
    except PermissionError:
        raise OSError("in use by a running program") from None
    try:
        _erase(Path(extended(str(aside))))
    except OSError:
        # Give what is left its name back, so the app still finds it.
        if os.path.lexists(aside) and not os.path.lexists(path):
            os.rename(aside, path)
        raise OSError("only partly deleted, a running program is using it") from None


def _erase(aside: Path) -> None:
    if isjunction(aside):
        os.rmdir(aside)  # the link only, never what it points to
    elif aside.is_dir() and not aside.is_symlink():
        shutil.rmtree(aside, **{ON_ERROR: _writable_again})
    else:
        try:
            os.unlink(aside)
        except PermissionError as exc:
            _writable_again(os.unlink, aside, exc)


def delete_as_admin(path: Path) -> None:
    """Delete with administrator rights, only where no normal user could swap
    something for a link while we work. Whatever else is inside stays."""
    left = _delete_trusted(str(path))
    if left:
        raise OSError(f"{left} left: in use, or owned by a user")


def _delete_trusted(path: str) -> int:
    """Returns how many entries had to stay."""
    if not os.path.isdir(path) or os.path.islink(path) or isjunction(path):
        try:
            (os.rmdir if isjunction(path) else os.unlink)(path)
        except OSError:
            return 1
        return 0
    if not native.trusted_owner(path):
        return 1
    left = sum(_delete_trusted(entry.path) for entry in list(os.scandir(path)))
    if not left:
        try:
            os.rmdir(path)
        except OSError:
            return 1
    return left


class _FileOperation(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


def recycle(path: Path) -> None:
    """Move to the Recycle Bin. Windows asks first if it would have to delete instead."""
    silent, no_confirm, undo, no_errors, warn = 0x4, 0x10, 0x40, 0x400, 0x4000
    request = _FileOperation(
        wFunc=3, pFrom=str(path).replace("/", "\\") + "\0", fFlags=silent | no_confirm | undo | no_errors | warn
    )
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(request))
    if code or request.fAnyOperationsAborted or os.path.lexists(path):
        raise OSError("Windows could not move it to the Recycle Bin")


class _BinInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def bin_contents() -> tuple[int, int]:
    """Bytes and number of items in the Recycle Bin, on all drives."""
    info = _BinInfo(cbSize=ctypes.sizeof(_BinInfo))
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)):
        return 0, 0
    return info.i64Size, info.i64NumItems


def empty_bin() -> None:
    no_confirm, no_progress, no_sound = 1, 2, 4
    code = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, no_confirm | no_progress | no_sound)
    if code:
        raise OSError("Windows could not empty the Recycle Bin")

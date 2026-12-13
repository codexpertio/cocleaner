"""Installing a new version on Windows, by running its setup."""

from __future__ import annotations

import ctypes
import shutil
import sys
from ctypes import wintypes as w

from ..core import update
from ..core.context import ActionError
from . import native
from .context import WinContext
from .helper import Cancelled


def can_install() -> bool:
    return bool(getattr(sys, "frozen", False))


def install(ctx: WinContext, release: update.Release, progress=lambda text: None) -> None:
    """Returns once the setup runs. The app must then close, the new one opens by itself."""
    folder = ctx.local / "CoCleaner/update"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    path = update.download(release, folder, progress)
    # Keep the file open without letting others write or replace it, then check it
    # again: what was checked is what Windows starts as administrator.
    read, share_read, open_existing = 0x80000000, 1, 3
    create = native.kernel32.CreateFileW
    create.restype = w.HANDLE
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
    lock = create(str(path), read, share_read, None, open_existing, 0, None)
    if lock == w.HANDLE(-1).value:
        raise ActionError("the downloaded file cannot be opened")
    update.verify(path, release)
    progress("Installing")
    try:
        setup = native.start(str(path), "/SILENT /SUPPRESSMSGBOXES /NORESTART", as_admin=True)
    except native.Refused:
        native.kernel32.CloseHandle(lock)
        raise Cancelled("Cancelled. The update was not installed.") from None
    number = native.kernel32.GetProcessId
    number.argtypes = (w.HANDLE,)
    _open_afterwards(number(setup))


def _open_afterwards(setup: int) -> None:
    """Open the app again, as the user, when the setup has ended."""
    program = native.command("gui")
    script = f"while (Get-Process -Id {setup} -ErrorAction SilentlyContinue) {{ Start-Sleep 1 }}; " \
        "Start-Process $env:CC_APP gui"
    native.later(script, app=program.split('"')[1] if program.startswith('"') else program.split()[0])


def restart() -> None:
    """Nothing to do: the setup is waiting for this process to end."""

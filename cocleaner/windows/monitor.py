"""Optional background check that warns when memory runs low."""

from __future__ import annotations

import ctypes
import subprocess
import time

from ..core.context import ActionError
from ..core.settings import Settings
from ..core.sizes import human
from . import native
from .context import WinContext
from .memory import group, processes, totals

# The one value CoCleaner keeps in the registry: the standard way to start at sign-in.
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "CoCleaner memory alert"
APP_ID = "CoCleaner"  # the installer gives the Start menu entry the same id
TOAST = """
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent('ToastText02')
$lines = $xml.GetElementsByTagName('text')
$lines.Item(0).AppendChild($xml.CreateTextNode($env:CC_TITLE)) | Out-Null
$lines.Item(1).AppendChild($xml.CreateTextNode($env:CC_TEXT)) | Out-Null
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:CC_APP).Show($toast)
"""


def set_enabled(_ctx: WinContext, enabled: bool) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if enabled:
            start = native.command("monitor")
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, start)
            subprocess.Popen(start, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
        else:
            try:
                winreg.DeleteValue(key, NAME)  # the running monitor sees the setting and ends
            except FileNotFoundError:
                pass


def notify(title: str, text: str) -> None:
    native.powershell(TOAST, title=title, text=text, app=APP_ID)


def watch(ctx: WinContext, every: int = 30, quiet: int = 900) -> int:
    already_exists = 183
    lock = native.kernel32.CreateMutexW(None, False, "Local\\CoCleanerMonitor")
    if ctypes.get_last_error() == already_exists:
        return 0
    last = -quiet
    while (settings := Settings.load(ctx.home)).low_memory:
        free = totals(ctx)["available"]
        if free < settings.low_memory_mb * 1024**2 and time.monotonic() - last >= quiet:
            last = time.monotonic()
            top = [f"{g.name} {human(g.memory)}" for g in group(processes(ctx), 0)[:3]]
            try:
                notify(f"Low memory: {human(free)} available", "Biggest: " + ", ".join(top))
            except (ActionError, OSError, subprocess.TimeoutExpired):
                pass  # notifications may be turned off; keep watching
        time.sleep(every)
    native.kernel32.CloseHandle(lock)
    return 0

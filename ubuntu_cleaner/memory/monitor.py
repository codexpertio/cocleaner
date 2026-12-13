"""Optional background check that warns when memory runs low."""

from __future__ import annotations

import fcntl
import subprocess
import time

from ..core.context import Context
from ..core.settings import Settings
from ..core.sizes import human
from . import group, processes, totals

AUTOSTART = ".config/autostart/ubuntu-cleaner-monitor.desktop"
ENTRY = """[Desktop Entry]
Type=Application
Name=Ubuntu Cleaner memory alert
Exec=ubuntu-cleaner monitor
NoDisplay=true
"""


def set_enabled(ctx: Context, enabled: bool) -> None:
    path = ctx.home / AUTOSTART
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ENTRY, encoding="utf-8")
        subprocess.Popen(["ubuntu-cleaner", "monitor"], start_new_session=True)
    else:
        path.unlink(missing_ok=True)  # the running monitor sees the setting and ends


def watch(ctx: Context, every: int = 30, quiet: int = 900) -> int:
    folder = ctx.home / ".local/state/ubuntu-cleaner"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "monitor.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # already running
        last = -quiet
        while (settings := Settings.load(ctx.home)).low_memory:
            free = totals(ctx)["available"]
            if free < settings.low_memory_mb * 1024**2 and time.monotonic() - last >= quiet:
                last = time.monotonic()
                top = [f"{g.name} {human(g.memory)}" for g in group(processes(ctx), 0)[:3]]
                subprocess.run(
                    ["notify-send", "-a", "Ubuntu Cleaner", "-i", "ubuntu-cleaner",
                     f"Low memory: {human(free)} available", "Biggest: " + ", ".join(top)],
                    check=False,
                )
            time.sleep(every)
    return 0

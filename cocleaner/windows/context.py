from __future__ import annotations

import csv
import io
import os
import subprocess
from functools import cached_property
from pathlib import Path
from typing import Callable

from ..core.settings import Settings


def _tasks() -> str:
    """Running programs, as CSV."""
    done = subprocess.run(
        [os.path.join(os.environ["SystemRoot"], "System32", "tasklist.exe"), "/FO", "CSV", "/NH"],
        stdin=subprocess.DEVNULL,  # a windowed exe has no input to pass on
        capture_output=True, text=True, errors="replace", check=True, timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return done.stdout


class WinContext:
    """Same role as core.context.Context. Tests pass a fake home."""

    def __init__(
        self, home: Path | None = None, tasks: Callable[[], str] = _tasks, settings: Settings | None = None
    ) -> None:
        self.home = Path(os.path.realpath(home or Path.home()))
        self.local = self.home / "AppData/Local"
        self.settings = settings or Settings.load(self.home)
        self.cancelled: Callable[[], bool] = lambda: False
        self._tasks = tasks

    @cached_property
    def process_names(self) -> set[str]:
        """Lower case, such as chrome.exe. Raises if Windows will not say."""
        return {row[0].lower() for row in csv.reader(io.StringIO(self._tasks())) if row}

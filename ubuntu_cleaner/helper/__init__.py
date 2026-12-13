"""The root helper and the client that talks to it.

The client sends one line of JSON naming rules, item keys and packages. The
helper scans again by itself and only removes what it finds and recognises.
It accepts no commands, and no path from the client is ever acted on.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

from ..core.context import ActionError, Context

HELPER = "/usr/libexec/ubuntu-cleaner-helper"


class Cancelled(Exception):
    """The password prompt was dismissed."""


def _command() -> tuple[list[str], dict[str, str]]:
    env = dict(os.environ)
    if os.path.exists(HELPER):
        return ([HELPER] if os.geteuid() == 0 else ["pkexec", HELPER]), env
    if os.geteuid() == 0:  # running from the source folder with sudo
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        return [sys.executable, "-m", "ubuntu_cleaner.helper.main"], env
    raise ActionError("install the package, or use sudo, to change system files")


def client(ctx: Context, progress: Callable[[str], None] = lambda text: None):
    """A function that sends actions to the helper and returns the outcome."""

    def send(actions: list[dict]) -> dict[tuple[str, str], str]:
        settings = ctx.settings
        request = {
            "actions": actions,
            "settings": {
                "temp_days": settings.temp_days,
                "journal_mb": settings.journal_mb,
                "exclude": settings.exclude,
            },
        }
        command, env = _command()
        outcome: dict[tuple[str, str], str] = {}
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
        ) as process:
            try:
                process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
            except BrokenPipeError:
                pass
            for line in process.stdout:
                event = json.loads(line)
                if "progress" in event:
                    progress(event["progress"])
                    if ctx.cancelled():
                        try:
                            process.stdin.write("cancel\n")
                            process.stdin.flush()
                        except BrokenPipeError:
                            pass
                else:
                    outcome[(event["rule"], event["key"])] = event["error"]
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
        if not outcome:
            if process.returncode in (126, 127):
                raise Cancelled("Cancelled. Nothing was changed.")
            if process.returncode:
                raise ActionError("the system helper failed")
        return outcome

    return send

"""One JSON line per action, in ~/.local/state/ubuntu-cleaner."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .context import Context


def log_file(ctx: Context) -> Path:
    return ctx.home / ".local/state/ubuntu-cleaner/history.jsonl"


def record(ctx: Context, entry: dict) -> None:
    path = log_file(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamped = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(stamped) + "\n")


def read(ctx: Context) -> list[dict]:
    try:
        lines = log_file(ctx).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries

"""One JSON line per action, in ~/.local/state/cocleaner."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from .context import Context


def log_file(ctx: Context) -> Path:
    if os.name == "nt":
        return ctx.home / "AppData/Local/CoCleaner/history.jsonl"
    return ctx.home / ".local/state/cocleaner/history.jsonl"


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

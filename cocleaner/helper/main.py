"""Runs as root through pkexec. Treats its input as hostile."""

from __future__ import annotations

import json
import os
import select
import sys

from .. import memory, update
from ..apps import remove_package
from ..core.context import Context
from ..core.settings import Settings
from ..rules import all_rules

LIMIT = 1024 * 1024
MEMORY = {"clear-swap": memory.clear_swap, "drop-cache": memory.drop_cache}


def _send(event: dict) -> None:
    try:
        print(json.dumps(event), flush=True)
    except BrokenPipeError:
        # The window was closed. Finish the current work rather than die halfway.
        sys.stdout = open(os.devnull, "w")


_stopped = False


def _stop_asked() -> bool:
    """True from the first "cancel" on, so that everything left is skipped."""
    global _stopped
    ready, _, _ = select.select([sys.stdin], [], [], 0)
    if ready and os.read(0, 64).startswith(b"cancel"):
        _stopped = True
    return _stopped


def _clean(ctx: Context, action: dict) -> None:
    rule = next((r for r in all_rules() if r.id == action.get("rule") and r.needs_root), None)
    wanted = action.get("keys")
    if rule is None or not isinstance(wanted, list):
        raise ValueError("unknown rule")
    _send({"progress": rule.title})
    items = [i for i in rule.scan(ctx) if i.key in set(map(str, wanted)) and not i.blocked]
    errors = rule.apply_all(ctx, items)
    found = {i.key for i in items}
    for key in map(str, wanted):
        error = errors.get(key, "") if key in found else "no longer there, or in use"
        _send({"rule": rule.id, "key": key, "error": error})


def _uninstall(ctx: Context, action: dict) -> None:
    name, packages = str(action.get("name")), action.get("packages")
    _send({"progress": f"Removing {name}"})
    error = ""
    try:
        remove_package(ctx, str(action.get("source")), name, [str(p) for p in packages or []])
    except Exception as exc:  # noqa: BLE001 - reported to the user
        error = str(exc) or type(exc).__name__
    _send({"rule": "uninstall", "key": name, "error": error})


def _memory(ctx: Context, action: dict) -> None:
    name = str(action.get("op"))
    error = ""
    try:
        MEMORY[name](ctx)
    except Exception as exc:  # noqa: BLE001 - reported to the user
        error = str(exc) or type(exc).__name__
    _send({"rule": "memory", "key": name, "error": error})


def _update(ctx: Context, action: dict) -> None:
    version, error = str(action.get("version")), ""
    try:
        update.install_as_root(ctx, version, lambda text: _send({"progress": text}))
    except Exception as exc:  # noqa: BLE001 - reported to the user
        error = str(exc) or type(exc).__name__
    _send({"rule": "update", "key": version, "error": error})


def main() -> int:
    if os.geteuid() != 0:
        print("This helper must run as root.", file=sys.stderr)
        return 1
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"
    os.chdir("/")
    # Unbuffered, so a later "cancel" is not swallowed by the first read.
    line = b""
    while not line.endswith(b"\n") and len(line) < LIMIT:
        char = os.read(0, 1)
        if not char:
            break
        line += char
    try:
        request = json.loads(line)
        actions = request["actions"]
        settings = Settings.parse(request.get("settings"))
    except (ValueError, KeyError, TypeError):
        print("Bad request.", file=sys.stderr)
        return 2
    handlers = {"clean": _clean, "uninstall": _uninstall, "memory": _memory, "update": _update}
    for action in actions:
        # A fresh look at the system for every step.
        ctx = Context(settings=settings)
        ctx.cancelled = _stop_asked
        try:
            handlers[action["type"]](ctx, action)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"Bad action: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

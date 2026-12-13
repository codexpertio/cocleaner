"""The administrator helper and the client that talks to it.

Same rules as on Ubuntu: the client names rules, item keys and memory tools. The
helper scans again by itself and only removes what it finds. It accepts no
commands and no paths. Both talk over a named pipe with a one-time key.
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
from multiprocessing.connection import Client, Listener
from typing import Callable

from ..core.context import ActionError
from ..core.settings import Settings
from . import memory, native
from .context import WinContext

PIPE = r"\\.\pipe\cocleaner-"
LIMIT = 1024 * 1024
MEMORY = {"drop-cache": memory.drop_cache}


class Cancelled(Exception):
    """The administrator prompt was dismissed."""


def client(ctx: WinContext, progress: Callable[[str], None] = lambda text: None):
    """A function that sends actions to the helper and returns the outcome."""

    def send(actions: list[dict]) -> dict[tuple[str, str], str]:
        address, key = PIPE + secrets.token_hex(8), secrets.token_bytes(32)
        listener = Listener(address, "AF_PIPE", authkey=key)
        words = native.command("helper", address, key.hex())
        program, _, arguments = words[1:].partition('" ') if words.startswith('"') else words.partition(" ")
        try:
            process = native.start(program, arguments, as_admin=True, hidden=True)
        except native.Refused as exc:
            listener.close()
            raise Cancelled(str(exc)) from None

        def unblock():
            """If the helper ends without calling back, stop waiting for it."""
            forever = 0xFFFFFFFF
            native.kernel32.WaitForSingleObject(process, forever)
            native.kernel32.CloseHandle(process)
            try:
                Client(address, "AF_PIPE", authkey=key).close()
            except (OSError, EOFError):
                pass

        threading.Thread(target=unblock, daemon=True).start()
        outcome: dict[tuple[str, str], str] = {}
        settings = ctx.settings
        with listener, listener.accept() as pipe:
            try:
                request = {"actions": actions, "settings": {"temp_days": settings.temp_days, "exclude": settings.exclude}}
                pipe.send_bytes(json.dumps(request).encode())
                told = False
                while True:
                    if ctx.cancelled() and not told:
                        told = True
                        pipe.send_bytes(b"cancel")
                    if not pipe.poll(0.2):
                        continue
                    event = json.loads(pipe.recv_bytes(LIMIT))
                    if "progress" in event:
                        progress(event["progress"])
                    elif "end" in event:
                        break
                    else:
                        outcome[(event["rule"], event["key"])] = event["error"]
            except (EOFError, OSError):
                pass  # it ended; what it did not report counts as failed
        if not outcome:
            raise ActionError("the administrator helper failed")
        return outcome

    return send


def _clean(ctx: WinContext, action: dict, send) -> None:
    from .rules import all_rules

    rule = next((r for r in all_rules() if r.id == action.get("rule") and r.needs_root), None)
    wanted = action.get("keys")
    if rule is None or not isinstance(wanted, list):
        raise ValueError("unknown rule")
    send({"progress": rule.title})
    wanted = list(map(str, wanted))
    items = [i for i in rule.scan(ctx) if i.key in wanted and not i.blocked]
    errors = rule.apply_all(ctx, items)
    found = {i.key for i in items}
    for key in wanted:
        send({"rule": rule.id, "key": key, "error": errors.get(key, "") if key in found else "no longer there, or in use"})


def _memory(ctx: WinContext, action: dict, send) -> None:
    name, error = str(action.get("op")), ""
    try:
        MEMORY[name](ctx)
    except Exception as exc:  # noqa: BLE001 - reported to the user
        error = str(exc) or type(exc).__name__
    send({"rule": "memory", "key": name, "error": error})


def serve(pipe) -> int:
    """Carry out one request. Treats everything it receives as hostile."""
    try:
        request = json.loads(pipe.recv_bytes(LIMIT))
        actions, settings = list(request["actions"]), Settings.parse(request.get("settings"))
    except (ValueError, KeyError, TypeError, OSError, EOFError):
        return 2
    stopped = False

    def cancelled() -> bool:
        nonlocal stopped
        try:
            if not stopped and pipe.poll(0):
                stopped = pipe.recv_bytes(LIMIT) == b"cancel"
        except (OSError, EOFError):
            stopped = True  # the window is gone
        return stopped

    def send(event: dict) -> None:
        try:
            pipe.send_bytes(json.dumps(event).encode())
        except OSError:
            pass  # the window was closed; finish the current step

    handlers = {"clean": _clean, "memory": _memory}
    for action in actions:
        ctx = WinContext(settings=settings)
        ctx.cancelled = cancelled
        try:
            handlers[action["type"]](ctx, action, send)
        except (ValueError, KeyError, TypeError, AttributeError):
            return 2
    send({"end": True})
    return 0


def main(address: str, key: str) -> int:
    if not native.is_admin() or not address.startswith(PIPE):
        print("This helper is started by CoCleaner.", file=sys.stderr)
        return 1
    with Client(address, "AF_PIPE", authkey=bytes.fromhex(key)) as pipe:
        return serve(pipe)

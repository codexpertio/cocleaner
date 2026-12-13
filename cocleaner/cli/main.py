from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .. import __version__
from ..core import history, update
from ..core.cleaner import clean
from ..core.context import ActionError
from ..core.models import SIGN_OUT, Method, Risk, total_size
from ..core.scanner import Result, scan
from ..core.sizes import human
from ..platform import TO_TRASH, WINDOWS, Context, all_rules, apps, helper, memory, monitor, target_uid, updater

if not WINDOWS:
    import pwd

ROOT = "administrator" if WINDOWS else "root"


def printable(text: str) -> str:
    """File names are untrusted: keep control characters off the terminal."""
    return "".join(c if c.isprintable() else "?" for c in text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cocleaner", description="Clean caches and leftovers, uninstall apps with their data, free memory.",
        epilog="Without a command, the window opens.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    if not WINDOWS:
        parser.add_argument("--user", help="whose home to work on (default: you, also under sudo)")
    commands = parser.add_subparsers(dest="command")

    look = commands.add_parser("scan", help="show what could be cleaned (changes nothing)")
    look.add_argument("rules", nargs="*", help="rule ids (default: all)")
    look.add_argument("-d", "--details", action="store_true", help="list every item")
    look.add_argument("--expert", action="store_true", help="include expert rules")
    look.add_argument("--json", action="store_true")

    wipe = commands.add_parser("clean", help="remove items (dry run unless --apply)")
    wipe.add_argument("rules", nargs="*", help="rule ids (default: all safe rules)")
    wipe.add_argument("--item", action="append", default=[], help="only this item (repeatable)")
    wipe.add_argument("--apply", action="store_true", help="actually remove")
    wipe.add_argument("-y", "--yes", action="store_true", help="do not ask")

    commands.add_parser("apps", help="list installed apps")

    drop = commands.add_parser("uninstall", help="remove an app and its data (dry run unless --apply)")
    drop.add_argument("app", help="name or id, as shown by 'apps'")
    drop.add_argument("--keep-data", action="store_true", help="leave the app's data alone")
    drop.add_argument("--permanent", action="store_true", help="delete data for good")
    drop.add_argument("--apply", action="store_true", help="actually remove")
    drop.add_argument("-y", "--yes", action="store_true", help="do not ask")

    ram = commands.add_parser("memory", help="show what uses memory")
    ram.add_argument("action", nargs="?", choices=[op for _, _, op, _ in memory.TOOLS])
    if WINDOWS:
        internal = commands.add_parser("helper", help="administrator part (started by the app)")
        internal.add_argument("address")
        internal.add_argument("key")
    commands.add_parser("monitor", help="low memory alert (started by the app)")
    fresh = commands.add_parser("update", help="look for a new version of CoCleaner")
    fresh.add_argument("--apply", action="store_true", help="download and install it")
    commands.add_parser("gui", help="open the window")
    commands.add_parser("history", help="show what was removed")
    return parser


def _pick(wanted: list[str], parser: argparse.ArgumentParser):
    rules = all_rules()
    known = {r.id: r for r in rules}
    unknown = [w for w in wanted if w not in known]
    if unknown:
        parser.error(f"unknown rule: {', '.join(unknown)} (known: {', '.join(known)})")
    return [known[w] for w in wanted] if wanted else rules


def _show(results: list[Result], details: bool) -> None:
    group = ""
    for result in sorted(results, key=lambda r: r.rule.group):
        rule = result.rule
        if not result.items and not result.error:
            continue
        if rule.group != group:
            group = rule.group
            print(f"\n{group}")
        if result.error:
            print(f"  {rule.id:<18} {rule.title:<32} {printable(result.error)}")
            continue
        size = total_size(result.items)
        sized = any(i.size is not None for i in result.items)
        flags = f"  (needs {ROOT})" if rule.needs_root else ""
        print(
            f"  {rule.id:<18} {rule.title:<32} {rule.risk.value:<7}"
            f"{human(size) if sized else '-':>10}  {len(result.items)} item(s){flags}"
        )
        if details:
            for item in result.items:
                extra = item.blocked or item.note
                shown = human(item.size) if item.size is not None else "-"
                print(f"      {shown:>10}  {printable(item.label)}" + (f"  [{printable(extra)}]" if extra else ""))


def _totals(results: list[Result]) -> None:
    for risk, text in ((Risk.SAFE, "Safe to clean"), (Risk.REVIEW, "Needs your review")):
        found = [(r.rule, i) for r in results if r.rule.risk is risk for i in r.items if not i.blocked]
        root = [i for rule, i in found if rule.needs_root]
        print(
            f"{text}: {human(total_size([i for _, i in found]))}"
            f" ({human(total_size(root))} of it needs {ROOT})"
        )


def _uid(args, parser) -> int:
    if WINDOWS or not args.user:
        return target_uid()
    try:
        return pwd.getpwnam(args.user).pw_uid
    except KeyError:
        parser.error(f"no such user: {args.user}")


def _context(uid: int) -> Context:
    return Context() if WINDOWS else Context(Path(pwd.getpwuid(uid).pw_dir))


def _scan(args, parser) -> int:
    rules = _pick(args.rules, parser)
    if not args.rules and not args.expert:
        rules = [r for r in rules if r.risk is not Risk.EXPERT]
    ctx = _context(_uid(args, parser))
    results = scan(ctx, rules)
    if args.json:
        data = [
            {
                "rule": r.rule.id,
                "risk": r.rule.risk.value,
                "needs_root": r.rule.needs_root,
                "error": r.error,
                "items": [
                    {"key": i.key, "label": i.label, "bytes": i.size, "blocked": i.blocked}
                    for i in r.items
                ],
            }
            for r in results
        ]
        print(json.dumps(data, indent=2))
        return 0
    print(f"Scanning for user home {ctx.home}. Nothing is changed.")
    _show(results, args.details)
    print()
    _totals(results)
    return 0


def _drop_root(uid: int) -> None:
    """Under sudo, delete user files as that user, never as root."""
    if not WINDOWS and os.geteuid() == 0 and uid != 0:
        user = pwd.getpwuid(uid)
        os.initgroups(user.pw_name, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(uid)


def _clean(args, parser) -> int:
    rules = _pick(args.rules, parser)
    if not args.rules:
        rules = [r for r in rules if r.risk is Risk.SAFE]
    uid = _uid(args, parser)
    ctx = _context(uid)

    results = scan(ctx, rules)
    if args.item:
        for result in results:
            result.items = [i for i in result.items if i.key in args.item]
    selected = [(r.rule, r.items) for r in results if r.items]
    ready = [(rule, i) for rule, items in selected for i in items if not i.blocked]

    _show(results, details=True)
    if not ready:
        print("\nNothing that can be cleaned.")
        return 0
    trash = [i for rule, i in ready if rule.method is Method.TRASH]
    delete = [i for rule, i in ready if rule.method is not Method.TRASH]
    print(f"\nDelete permanently: {len(delete)} item(s), {human(total_size(delete))}")
    print(f"{'Move ' + TO_TRASH + ':':<19} {len(trash)} item(s), {human(total_size(trash))}")
    logins = sorted({rule.title for rule, _ in ready if rule.signs_out})
    if logins:
        print(f"WARNING: {SIGN_OUT} Affects: {', '.join(logins)}.")

    if not args.apply:
        print("Dry run. Add --apply to do it.")
        return 0
    if not _confirmed(args):
        return 1

    # Started with sudo: system items as root, then user files as the user.
    report = clean(
        ctx, selected, helper.client(ctx, lambda text: print(f"{text}...")),
        before_user_items=lambda: _drop_root(uid),
    )
    _report(report)
    return 0


def _confirmed(args) -> bool:
    if args.yes:
        return True
    try:
        answer = input("Continue? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() in ("y", "yes"):
        return True
    print("Cancelled. Nothing was changed.")
    return False


def _report(report) -> None:
    print(f"\nFreed {human(report.freed)}.")
    if report.trashed:
        print(f"Moved {human(report.trashed)} {TO_TRASH} (space is freed when you empty it).")
    for rule, item, reason in report.skipped:
        print(f"Skipped {rule.id}: {printable(item.label)}: {printable(reason)}")


def _apps(args, parser) -> int:
    for app in apps.list_apps(_context(_uid(args, parser))):
        print(f"{app.source:<9}{human(app.size) if app.size else '-':>10}  {printable(app.name)}  ({printable(app.ident)})")
    return 0


def _uninstall(args, parser) -> int:
    uid = _uid(args, parser)
    ctx = _context(uid)
    found_apps = apps.list_apps(ctx)
    wanted = args.app.lower()
    found = [a for a in found_apps if wanted in (a.ident.lower(), a.name.lower())]
    if len(found) != 1:
        parser.error(f"{'several apps match' if found else 'no such app'}: {args.app} (see 'apps')")
    app = found[0]
    plan = apps.make_plan(ctx, app)
    if plan.blocked:
        print(f"Cannot remove {app.name}: {plan.blocked}")
        return 1
    sure, maybe = ([], []) if args.keep_data else apps.find_data(ctx, app, found_apps)
    print(f"{printable(app.name)} ({app.source})")
    for package in plan.packages:
        print(f"  package  {package}")
    for item in [*app.files, *sure]:
        print(f"  data     {human(item.size):>10}  {printable(item.label)}" + (f"  [{item.blocked}]" if item.blocked else ""))
    for item in maybe:
        print(f"  kept     {human(item.size):>10}  {printable(item.label)}  [might belong to it]")
    logins = "" if args.keep_data and app.source != "snap" else apps.sign_out_warning(ctx, app, sure)
    for warning in [w for w in (logins, *plan.warnings) if w]:
        print(f"  warning: {warning}")
    print("Data is deleted permanently." if args.permanent else f"Data goes {TO_TRASH}.")
    if not args.apply:
        print("Dry run. Add --apply to do it.")
        return 0
    if memory.running(ctx, app):
        print(f"{app.name} is running. Close it first.")
        return 1
    if not _confirmed(args):
        return 1
    send = helper.client(ctx)

    def send_then_drop(actions):
        outcome = send(actions)
        _drop_root(uid)
        return outcome

    if not WINDOWS and not app.needs_root:
        _drop_root(uid)
    _report(apps.uninstall(ctx, app, plan, sure, args.permanent, send_then_drop))
    print(f"Removed {printable(app.name)}" + (f" ({human(app.size)})." if app.size else "."))
    return 0


def _memory(args, parser) -> int:
    uid = _uid(args, parser)
    ctx = _context(uid)
    before = memory.totals(ctx)
    if args.action:
        error = helper.client(ctx)([{"type": "memory", "op": args.action}]).get(("memory", args.action))
        if error:
            print(f"Not done: {error}")
            return 1
        after = memory.totals(ctx)
        print(f"Available memory: {human(before['available'])} -> {human(after['available'])}")
        return 0
    print(f"RAM   {human(before['available'])} available of {human(before['total'])}")
    print(f"Swap  {human(before['swap_total'] - before['swap_free'])} used of {human(before['swap_total'])}\n")
    for entry in memory.group(memory.processes(ctx), uid, apps.list_apps(ctx))[:15]:
        print(f"{human(entry.memory):>10}  {printable(entry.name)}")
    return 0


def _history(args, parser) -> int:
    entries = history.read(_context(_uid(args, parser)))
    if not entries:
        print("Nothing cleaned yet.")
    for entry in entries:
        print(
            f"{entry.get('time', '?')}  {entry.get('rule', '?'):<18} {entry.get('method', '?'):<7}"
            f"{human(entry.get('bytes')):>10}  {len(entry.get('paths', []))} path(s)"
        )
    return 0


def _update(args, parser) -> int:
    release = update.latest()
    if not update.is_newer(release):
        print(f"You have the newest version, {__version__}.")
        return 0
    print(f"CoCleaner {release.version} is available. You have {__version__}.")
    if not args.apply:
        print("Add --apply to install it.")
    elif not updater.can_install():
        print(f"Download it from {update.PAGE}")
    else:
        updater.install(_context(target_uid()), release, lambda text: print(f"{text}..."))
        print("The setup is running." if WINDOWS else "Installed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command in (None, "gui"):
        from ..gui.app import run

        return run()
    if args.command == "monitor":
        return monitor.watch(Context())
    if args.command == "helper":
        return helper.main(args.address, args.key)
    commands = {
        "scan": _scan, "clean": _clean, "apps": _apps, "uninstall": _uninstall,
        "memory": _memory, "history": _history, "update": _update,
    }
    try:
        return commands[args.command](args, parser)
    except helper.Cancelled as exc:
        print(exc)
        return 1
    except ActionError as exc:
        print(f"Failed: {printable(str(exc))}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

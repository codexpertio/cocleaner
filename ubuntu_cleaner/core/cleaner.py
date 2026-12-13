"""Removes what the user picked: system items through the helper, the rest here."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from . import history
from .context import Context
from .models import Item, Method, Rule, total_size

# Takes helper actions, returns {(rule id, item key): reason it failed, or ""}.
Helper = Callable[[list[dict]], "dict[tuple[str, str], str]"]


@dataclass
class Report:
    done: list[tuple[Rule, Item]] = field(default_factory=list)
    skipped: list[tuple[Rule, Item, str]] = field(default_factory=list)

    def _size(self, trash: bool) -> int:
        return total_size([i for r, i in self.done if (r.method is Method.TRASH) == trash])

    @property
    def freed(self) -> int:
        return self._size(False)

    @property
    def trashed(self) -> int:
        return self._size(True)


def clean(
    ctx: Context,
    selected: list[tuple[Rule, list[Item]]],
    helper: Helper | None = None,
    progress: Callable[[str], None] = lambda text: None,
    before_user_items: Callable[[], None] = lambda: None,
) -> Report:
    """System items go first: if the password is refused, nothing has changed."""
    report = Report()
    ready = []
    for rule, items in selected:
        for item in items:
            if item.blocked:
                report.skipped.append((rule, item, item.blocked))
        free = [i for i in items if not i.blocked]
        if free:
            ready.append((rule, free))

    system = [(r, i) for r, i in ready if r.needs_root]
    outcome: dict[tuple[str, str], str] = {}
    if system and helper:
        outcome = helper(
            [{"type": "clean", "rule": r.id, "keys": [i.key for i in items]} for r, items in system]
        )
    before_user_items()
    for rule, items in system:
        errors = {i.key: outcome.get((rule.id, i.key), "needs root") for i in items}
        _note(ctx, report, rule, items, {k: e for k, e in errors.items() if e})

    # Empty the Trash first, or it would also delete what this run moves there.
    for rule, items in sorted(ready, key=lambda pair: pair[0].id != "trash"):
        if not rule.needs_root:
            progress(rule.title)
            _note(ctx, report, rule, items, rule.apply_all(ctx, items))
    return report


def _note(ctx: Context, report: Report, rule: Rule, items: list[Item], errors: dict) -> None:
    removed = [i for i in items if i.key not in errors]
    report.done += [(rule, i) for i in removed]
    report.skipped += [(rule, i, errors[i.key]) for i in items if i.key in errors]
    if removed:
        history.record(
            ctx,
            {
                "rule": rule.id,
                "title": rule.title,
                "method": rule.method.value,
                "bytes": total_size(removed),
                "paths": [str(p) for i in removed for p in i.paths] or [i.label for i in removed],
                "failed": len(errors),
            },
        )

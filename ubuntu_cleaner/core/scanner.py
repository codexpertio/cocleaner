from __future__ import annotations

from dataclasses import dataclass, field

from .context import Context
from .models import Item, Rule
from .safety import excluded


@dataclass
class Result:
    rule: Rule
    items: list[Item] = field(default_factory=list)
    error: str = ""


def scan(ctx: Context, rules: list[Rule]) -> list[Result]:
    """Read-only. One broken rule never stops the others."""
    results = []
    for rule in rules:
        try:
            items = rule.scan(ctx)
            for item in items:
                if not item.blocked and any(excluded(p, ctx) for p in item.paths):
                    item.blocked = "on your never-touch list"
            items.sort(key=lambda i: i.size or 0, reverse=True)
            results.append(Result(rule, items))
        except PermissionError:
            results.append(Result(rule, error="only root can read this, use: sudo ubuntu-cleaner scan"))
        except Exception as exc:  # noqa: BLE001 - report it and carry on
            results.append(Result(rule, error=f"{type(exc).__name__}: {exc}"))
    return results

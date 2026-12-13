from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .context import Context
from .sizes import Usage


SIGN_OUT = "This can sign you out of apps and websites. Make sure you know your passwords first."


class Risk(str, Enum):
    SAFE = "safe"
    REVIEW = "review"
    EXPERT = "expert"


class Method(str, Enum):
    DELETE = "delete"
    TRASH = "trash"
    SYSTEM = "system"  # needs the root helper


@dataclass
class Item:
    key: str
    label: str
    paths: tuple[Path, ...] = ()
    usage: Usage = field(default_factory=Usage)
    fixed_size: int | None = None  # for things measured by a tool, not by files
    blocked: str = ""
    note: str = ""

    @property
    def size(self) -> int | None:
        if self.fixed_size is not None:
            return self.fixed_size
        return self.usage.reclaimable if self.paths else None


def total_size(items: list[Item]) -> int:
    """Combined size, counting files shared between items correctly."""
    usage = Usage()
    fixed = 0
    for item in items:
        if item.fixed_size is not None:
            fixed += item.fixed_size
        else:
            usage.merge(item.usage)
    return usage.reclaimable + fixed


class Rule:
    id: str
    title: str
    group: str
    risk: Risk
    method: Method = Method.SYSTEM
    effect: str = ""  # what happens if the items are removed
    signs_out: bool = False  # removing this can end logins

    @property
    def needs_root(self) -> bool:
        return self.method is Method.SYSTEM

    def scan(self, ctx: Context) -> list[Item]:
        raise NotImplementedError

    def allowed_roots(self, ctx: Context) -> list[Path]:
        """Folders this rule may remove things from."""
        return []

    def exempt_roots(self, ctx: Context) -> list[Path]:
        """Places inside /etc or /usr this rule may remove its exact findings from."""
        return []

    def apply(self, ctx: Context, item: Item) -> None:
        """Remove one item or raise."""
        from .remove import remove_paths

        remove_paths(
            ctx, item.paths, self.allowed_roots(ctx), self.exempt_roots(ctx),
            trash=self.method is Method.TRASH,
        )

    def apply_all(self, ctx: Context, items: list[Item]) -> dict[str, str]:
        """Remove items one by one. Returns the reason for each one that failed."""
        errors = {}
        for item in items:
            if ctx.cancelled():
                errors[item.key] = "cancelled"
                continue
            try:
                self.apply(ctx, item)
            except Exception as exc:  # noqa: BLE001 - one failure must not stop the rest
                errors[item.key] = str(exc) or type(exc).__name__
        return errors

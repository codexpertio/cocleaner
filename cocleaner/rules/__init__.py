from __future__ import annotations

from ..core.models import Rule
from ..leftovers import LEFTOVER_RULES
from .system import SYSTEM_RULES
from .user import USER_RULES


def all_rules() -> list[Rule]:
    return [cls() for cls in (*SYSTEM_RULES, *LEFTOVER_RULES, *USER_RULES)]

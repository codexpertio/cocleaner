"""Preferences, stored in ~/.config/cocleaner/settings.json."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

FILE = "AppData/Local/CoCleaner/settings.json" if os.name == "nt" else ".config/cocleaner/settings.json"
LIMITS = {"temp_days": (1, 365), "journal_mb": (50, 10_000), "low_memory_mb": (256, 64_000)}


@dataclass
class Settings:
    expert: bool = False
    check_updates: bool = True
    temp_days: int = 7
    journal_mb: int = 200
    low_memory: bool = False
    low_memory_mb: int = 1024
    exclude: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, data: object) -> "Settings":
        """Take valid values, keep the default for anything else."""
        found = cls()
        if not isinstance(data, dict):
            return found
        for name in ("expert", "low_memory", "check_updates"):
            if isinstance(data.get(name), bool):
                setattr(found, name, data[name])
        for name, (low, high) in LIMITS.items():
            if type(data.get(name)) is int:
                setattr(found, name, min(max(data[name], low), high))
        if isinstance(data.get("exclude"), list):
            found.exclude = [p for p in data["exclude"] if isinstance(p, str) and os.path.isabs(p)]
        return found

    @classmethod
    def load(cls, home: Path) -> "Settings":
        try:
            return cls.parse(json.loads((home / FILE).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return cls()

    def save(self, home: Path) -> None:
        path = home / FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")

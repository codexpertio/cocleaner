"""Launchers, and matching names of apps to names of folders."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

# Programs that run other programs: their name says nothing about the app.
GENERIC = {
    "env", "sh", "bash", "dash", "python", "python3", "perl", "ruby", "node", "java", "gjs",
    "electron", "flatpak", "snap", "wine", "xdg-open", "pkexec", "sudo", "gtk-launch", "gapplication",
}
# Folder names shared by the whole desktop, never treated as one app's data.
SHARED = {
    "applications", "autostart", "bin", "cache", "config", "dbus1", "dconf", "desktopdirectories",
    "evolution", "fontconfig", "fonts", "gnome", "gnupg", "goa10", "gtk30", "gtk40", "gvfsmetadata",
    "ibus", "icons", "keyrings", "local", "menus", "mime", "nautilus", "pki", "profile", "pulse",
    "recentlyused", "share", "sounds", "ssh", "state", "systemd", "themes", "thumbnails", "trash",
    "var", "wireplumber", "xdgdesktopportal",
}
SUFFIX = re.compile(r"[-_.](stable|bin|desktop|client|gtk|qt|app|common)$")


def normal(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def variants(*names: str) -> set[str]:
    """Normalised forms of app names, without ones too vague to match on."""
    found = set()
    for name in names:
        name = name.lower().split(":")[0]
        for form in (name, SUFFIX.sub("", name)):
            if form not in GENERIC and len(normal(form)) >= 3:
                found.add(normal(form))
    return found - SHARED


def exec_program(command: str) -> str | None:
    """The program an Exec line starts, skipping 'env NAME=value' prefixes."""
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if words and Path(words[0]).name == "env":
        words = words[1:]
        while words and (words[0].startswith("-") or "=" in words[0]):
            # These options take the next word as their value.
            words = words[2 if words[0] in ("-u", "--unset", "-C", "--chdir") else 1 :]
    return words[0] if words else None


def read_launcher(path: Path) -> dict[str, str]:
    """Keys of the [Desktop Entry] section."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    section, keys = "", {}
    for line in text.splitlines():
        if line.startswith("["):
            section = line.strip()
        elif section == "[Desktop Entry]" and "=" in line:
            key, value = line.split("=", 1)
            keys.setdefault(key.strip(), value.strip())
    return keys

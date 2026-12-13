"""Finding and downloading new versions from the project's GitHub releases.

Nothing about the user is sent. GitHub sees what any web server sees: the
address of the computer and that CoCleaner asks.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .. import __version__
from .context import ActionError

REPO = "codexpertio/cocleaner"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
FILES = f"https://github.com/{REPO}/releases/download/"
PAGE = f"https://github.com/{REPO}/releases/latest"
FILE = "CoCleaner-Setup-{}.exe" if os.name == "nt" else "cocleaner_{}_all.deb"
DAY = 86400
LIMIT = 300 * 1024**2


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    sha256: str


def number(version: str) -> tuple[int, ...]:
    """Comparable form of "1.2.3". Anything else is older than everything."""
    found = re.fullmatch(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})", version)
    return tuple(map(int, found.groups())) if found else ()


def is_newer(release: Release | None) -> bool:
    return release is not None and number(release.version) > number(__version__)


def parse(data: object) -> Release | None:
    """The file for this system in GitHub's answer. Only our own, with a checksum."""
    if not isinstance(data, dict):
        return None
    version = str(data.get("tag_name", "")).removeprefix("v")
    if not number(version):
        return None
    name = FILE.format(version)
    for asset in data.get("assets") or []:
        url, digest = str(asset.get("browser_download_url")), str(asset.get("digest"))
        if asset.get("name") == name and url == f"{FILES}v{version}/{name}" and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            return Release(version, url, digest.removeprefix("sha256:"))
    return None


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "CoCleaner"})
    answer = urllib.request.urlopen(request, timeout=30)
    if not answer.geturl().startswith("https://"):
        answer.close()
        raise ActionError("the download is not encrypted")
    return answer


def latest() -> Release | None:
    """The newest release. Raises ActionError when GitHub cannot be reached."""
    try:
        with _open(LATEST) as answer:
            return parse(json.loads(answer.read(5 * 1024**2)))
    except (OSError, ValueError) as exc:
        raise ActionError(f"could not look for updates: {exc}") from exc


def find(memory: Path) -> Release | None:
    """A newer release, asking GitHub at most once a day. Remembers the answer in a file."""
    try:
        kept = json.loads(memory.read_text(encoding="utf-8"))
        age = time.time() - float(kept["checked"])
        release = Release(**kept["release"]) if kept["release"] else None
    except (OSError, ValueError, KeyError, TypeError):
        age, release = DAY, None
    if not 0 <= age < DAY:
        release = latest()
        memory.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"checked": time.time(), "release": asdict(release) if release else None})
        memory.write_text(text, encoding="utf-8")
    return release if is_newer(release) else None


def download(release: Release, folder: Path, progress: Callable[[str], None] = lambda text: None) -> Path:
    """Fetch the file into a folder and check it."""
    path = folder / FILE.format(release.version)
    done = shown = 0
    try:
        with _open(release.url) as answer, path.open("wb") as out:
            size = int(answer.headers.get("Content-Length") or 0)
            while block := answer.read(256 * 1024):
                done += len(block)
                if done > LIMIT:
                    raise ActionError("the download is too large")
                out.write(block)
                percent = done * 100 // size if size else 0
                if percent >= shown + 5:
                    shown = percent
                    progress(f"Downloading {percent}%")
    except (OSError, ValueError) as exc:
        path.unlink(missing_ok=True)
        raise ActionError(f"the download failed: {exc}") from exc
    verify(path, release)
    return path


def verify(path: Path, release: Release) -> None:
    with path.open("rb") as file:
        digest = hashlib.sha256()
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
        if digest.hexdigest() != release.sha256:
            raise ActionError("the downloaded file is damaged, try again later")

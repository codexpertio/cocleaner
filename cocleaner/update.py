"""Installing a new version on Ubuntu. The helper downloads it itself, as root."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from . import helper
from .core import update
from .core.context import ActionError, Context


def can_install() -> bool:
    return os.path.exists(helper.HELPER)


def install(ctx: Context, release: update.Release, progress=lambda text: None) -> None:
    """Asks for the password, then returns when the new version is in place."""
    outcome = helper.client(ctx, progress)([{"type": "update", "version": release.version}])
    error = outcome.get(("update", release.version), "no answer from the helper")
    if error:
        raise ActionError(error)


def install_as_root(ctx: Context, version: str, progress) -> None:
    """Runs in the helper. Asks GitHub again, so nothing the window says is trusted."""
    release = update.latest()
    if not update.is_newer(release):
        raise ActionError("there is no newer version")
    if release.version != version:
        raise ActionError("another version came out meanwhile, look for updates again")
    with tempfile.TemporaryDirectory(prefix="cocleaner-") as folder:
        os.chmod(folder, 0o755)  # apt reads it as another user
        path = update.download(release, Path(folder), progress)
        about = (ctx.run(["dpkg-deb", "-f", str(path), "Package", "Version"]) or "").split()
        if about != ["Package:", "cocleaner", "Version:", release.version]:
            raise ActionError("the downloaded file is not this app")
        progress("Installing")
        ctx.act(["apt-get", "install", "-y", "--no-remove", str(path)])


def restart() -> None:
    """Replace this process with the new version. Call when the window is gone."""
    os.execv("/usr/bin/cocleaner", ["cocleaner"])

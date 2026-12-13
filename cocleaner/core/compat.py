"""Stand-ins for Python features newer than 3.10, which Ubuntu 22.04 has."""

import os
import shutil
import sys

# Junctions exist only on Windows, where the app comes with a newer Python.
isjunction = getattr(os.path, "isjunction", lambda path: False)


def rmtree_at(name: str, folder: int) -> None:
    """Delete the folder `name` inside the open folder `folder`.

    This runs as root on folders other users can write to, so every step is
    taken relative to an open folder and a link is never followed. Swapping a
    folder for a link meanwhile makes it fail instead of deleting elsewhere.
    """
    if sys.version_info >= (3, 11):
        shutil.rmtree(name, dir_fd=folder)
    else:
        _rmtree_at(name, folder)


def _rmtree_at(name: str, folder: int) -> None:
    inside = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
    try:
        with os.scandir(inside) as entries:
            found = [(entry.name, entry.is_dir(follow_symlinks=False)) for entry in entries]
        for child, is_folder in found:
            if is_folder:
                _rmtree_at(child, inside)
            else:
                os.unlink(child, dir_fd=inside)
    finally:
        os.close(inside)
    os.rmdir(name, dir_fd=folder)

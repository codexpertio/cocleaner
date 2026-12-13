# ruff: noqa: F401
"""The parts that differ between Ubuntu and Windows, behind the same names.

The window and the command line import from here and work on both systems.
"""

import os

if os.name == "nt":
    from .windows import apps, helper, memory, monitor, update as updater
    from .windows.context import WinContext as Context, target_uid
    from .windows.native import open_trash, show_in_folder
    from .windows.rules import all_rules

    WINDOWS = True
    TRASH = "Recycle Bin"
    TO_TRASH = "to the Recycle Bin"
    NEEDS_ROOT = "needs administrator approval"
else:
    from . import apps, helper, memory, update as updater
    from .core.context import Context, target_uid
    from .desktop import open_trash, show_in_folder
    from .memory import monitor
    from .rules import all_rules

    WINDOWS = False
    TRASH = "Trash"
    TO_TRASH = "to Trash"
    NEEDS_ROOT = "needs password"

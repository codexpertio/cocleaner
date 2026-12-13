"""Opening things in Ubuntu's file manager. Only used by the window."""

from pathlib import Path


def open_trash() -> None:
    from gi.repository import Gio

    Gio.AppInfo.launch_default_for_uri("trash:///", None)


def show_in_folder(window, path: Path) -> None:
    from gi.repository import Gio, Gtk

    Gtk.FileLauncher(file=Gio.File.new_for_path(str(path))).open_containing_folder(window, None, None)

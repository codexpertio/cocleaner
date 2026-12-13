from __future__ import annotations

import os
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import __version__  # noqa: E402
from ..core import history, update  # noqa: E402
from ..platform import WINDOWS, Context, helper, monitor, target_uid, updater  # noqa: E402
from .clean import CleanPage  # noqa: E402
from .common import in_background, name, tell, ui  # noqa: E402
from .memory import MemoryPage  # noqa: E402
from .other import HistoryPage, OverviewPage, preferences  # noqa: E402
from .uninstall import UninstallPage  # noqa: E402

APP_ID = "io.github.mukto90.cocleaner"
PAGES = (
    ("overview", "Overview", "computer-symbolic"),
    ("clean", "Clean", "edit-clear-all-symbolic"),
    ("uninstall", "Uninstall", "user-trash-symbolic"),
    ("memory", "Memory", "power-profile-performance-symbolic"),
    ("history", "History", "document-open-recent-symbolic"),
)
CSS = """
@define-color accent_bg_color #c4421a;
@define-color accent_fg_color #ffffff;
@define-color accent_color #e0592b;
.risk { border-radius: 99px; padding: 2px 9px; background: alpha(currentColor, 0.1); }
.risk.review { background: alpha(@warning_bg_color, 0.35); }
.risk.expert { background: alpha(@error_bg_color, 0.3); }
"""
SHORTCUTS = (
    ("Scan again", "F5"), ("Search apps", "<Control>f"), ("Switch page", "<Alt>1...5"),
    ("Preferences", "<Control>comma"), ("Close dialog", "Escape"), ("Quit", "<Control>q"),
)


class Window(Adw.ApplicationWindow):
    def __init__(self, app) -> None:
        super().__init__(application=app, title="CoCleaner", default_width=1000, default_height=700)
        self.set_size_request(360, 400)
        self.overview = OverviewPage(self)
        self.clean = CleanPage(self)
        self.uninstall = UninstallPage(self)
        self.memory = MemoryPage(self)
        self.history = HistoryPage(self)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.menu = Gtk.ListBox()
        self.menu.add_css_class("navigation-sidebar")
        for key, title, icon in PAGES:
            self.stack.add_named(getattr(self, key), key)
            box = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8)
            box.append(Gtk.Image.new_from_icon_name(icon))
            box.append(Gtk.Label(label=title))
            line = Gtk.ListBoxRow(child=box)
            name(line, title)
            self.menu.append(line)
        self.menu.connect("row-activated", lambda _, line: self.go(PAGES[line.get_index()][0]))

        side = Adw.ToolbarView(content=self.menu)
        side.add_top_bar(Adw.HeaderBar())

        header = Adw.HeaderBar()
        self.refresh = Gtk.Button(icon_name="view-refresh-symbolic", action_name="win.rescan", tooltip_text="Scan again")
        name(self.refresh, "Scan again")
        menu = Gio.Menu()
        menu.append("Preferences", "win.preferences")
        menu.append("Check for Updates", "win.update")
        menu.append("Keyboard Shortcuts", "win.shortcuts")
        menu.append("About CoCleaner", "win.about")
        more = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True, tooltip_text="Menu")
        name(more, "Menu")
        header.pack_end(more)
        header.pack_end(self.refresh)
        main = Adw.ToolbarView(content=self.stack)
        main.add_top_bar(header)
        self.banner = Adw.Banner(button_label="Update")
        self.banner.connect("button-clicked", lambda _: self._update())
        main.add_top_bar(self.banner)
        self.release = None
        self.updating = False

        self.content = Adw.NavigationPage(child=main, title="Overview")
        self.split = Adw.NavigationSplitView(
            sidebar=Adw.NavigationPage(child=side, title="CoCleaner"), content=self.content,
            min_sidebar_width=190, max_sidebar_width=230, show_content=True,
        )
        self.toasts = Adw.ToastOverlay(child=self.split)
        self.set_content(self.toasts)
        for width, view in ((860, self.uninstall.split), (640, self.split)):
            point = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"max-width: {width}sp"))
            point.add_setter(view, "collapsed", True)
            if view is self.split:  # only one breakpoint applies at a time
                point.add_setter(self.uninstall.split, "collapsed", True)
            self.add_breakpoint(point)

        actions = {
            "rescan": self.rescan, "search": self._search, "about": self._about,
            "update": lambda: self._look_for_update(asked=True),
            "preferences": lambda: preferences(self).present(self), "shortcuts": self._shortcuts,
        }
        for number, (key, _, _) in enumerate(PAGES, 1):
            actions[f"page{number}"] = lambda k=key: self.go(k)
        for key, action in actions.items():
            entry = Gio.SimpleAction.new(key, None)
            entry.connect("activate", lambda *_, act=action: act())
            self.add_action(entry)

        self.connect("close-request", self._closing)
        self.go("overview")
        self.clean.rescan()
        if Context().settings.check_updates:
            self._look_for_update()

    def go(self, key: str) -> None:
        index = [p[0] for p in PAGES].index(key)
        self.menu.select_row(self.menu.get_row_at_index(index))
        self.stack.set_visible_child_name(key)
        self.content.set_title(PAGES[index][1])
        self.split.set_show_content(True)
        self.refresh.set_visible(key != "history")
        if key == "uninstall" and not self.uninstall.loaded:
            self.uninstall.rescan()
        elif key in ("memory", "history", "overview"):
            getattr(self, key).refresh()

    def rescan(self) -> None:
        shown = self.stack.get_visible_child_name()
        if shown == "uninstall":
            self.uninstall.rescan()
        elif shown == "memory":
            self.memory.refresh()
        else:
            self.clean.rescan()

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False, timeout=4))

    def _search(self) -> None:
        self.go("uninstall")
        self.uninstall.focus_search()

    def _closing(self, _) -> bool:
        if self.clean.busy or self.uninstall.busy or self.updating:
            self.toast("Still working. You can close the window when it is done.")
            return True
        return False

    # ------------------------------------------------------------ updates

    def _look_for_update(self, asked: bool = False) -> None:
        if self.updating:
            return

        def work():
            if not asked:
                return update.find(history.log_file(Context()).with_name("update.json"))
            release = update.latest()
            return release if update.is_newer(release) else None

        def done(release, error):
            if release:
                self.release = release
                self.banner.set_title(f"CoCleaner {release.version} is available")
                self.banner.set_revealed(True)
            elif asked:
                self.toast(str(error) if error else f"You have the newest version, {__version__}")

        in_background(work, done)

    def _update(self) -> None:
        if not updater.can_install():
            Gtk.UriLauncher(uri=update.PAGE).launch(self, None, None)
            return
        if self.clean.busy or self.uninstall.busy:
            self.toast("Still working. Update when it is done.")
            return
        release, self.updating = self.release, True
        self.banner.set_button_label(None)
        self.banner.set_title("Starting the update…")
        # Nothing else may change the system meanwhile.
        self.split.set_sensitive(False)

        def done(_, error):
            self.updating = False
            self.split.set_sensitive(True)
            if error:
                self.banner.set_button_label("Update")
                self.banner.set_title(f"CoCleaner {release.version} is available")
                if isinstance(error, helper.Cancelled):
                    self.toast(str(error))
                else:
                    tell(self, "Could not update", f"{error}\n\nYour current version is unchanged.")
                return
            app = self.get_application()
            app.updated = True
            app.quit()

        in_background(
            lambda: updater.install(Context(), release, lambda text: ui(self.banner.set_title, f"{text}…")), done
        )

    def _shortcuts(self) -> None:
        section = Gtk.ShortcutsSection(visible=True)
        listing = Gtk.ShortcutsGroup(title="General")
        for title, keys in SHORTCUTS:
            listing.append(Gtk.ShortcutsShortcut(title=title, accelerator=keys))
        section.append(listing)
        window = Gtk.ShortcutsWindow(transient_for=self, modal=True)
        window.set_child(section)
        window.present()

    def _about(self) -> None:
        Adw.AboutDialog(
            application_name="CoCleaner", application_icon="cocleaner", version=__version__,
            license_type=Gtk.License.GPL_3_0_ONLY, website="https://github.com/codexpertio/cocleaner",
            comments="Clean caches and leftovers, uninstall apps with their data, and free memory.\n\n"
            "Not affiliated with Canonical, Microsoft or the makers of CCleaner.",
        ).present(self)


class Application(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)
        self.updated = False
        self.connect("activate", self._activate)

    def _activate(self, _) -> None:
        window = self.get_active_window()
        if not window:
            if WINDOWS:  # the app's own icons sit next to the program
                Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(_icons()))
            Gtk.Window.set_default_icon_name("cocleaner")
            style = Gtk.CssProvider()
            style.load_from_data(CSS, -1)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            quit_action = Gio.SimpleAction.new("quit", None)
            window = Window(self)
            quit_action.connect("activate", lambda *_: window.close())
            self.add_action(quit_action)
            accels = {
                "app.quit": ["<Control>q"], "win.rescan": ["F5", "<Control>r"],
                "win.search": ["<Control>f"], "win.preferences": ["<Control>comma"],
                **{f"win.page{n}": [f"<Alt>{n}"] for n in range(1, len(PAGES) + 1)},
            }
            for action, keys in accels.items():
                self.set_accels_for_action(action, keys)
        window.present()


def _icons() -> Path:
    packaged = getattr(sys, "_MEIPASS", None)
    return Path(packaged) / "icons" if packaged else Path(__file__).parents[2] / "packaging"


def _become_user() -> None:
    """Started with sudo: the window must not run as root."""
    import pwd

    uid = target_uid()
    if os.geteuid() == 0 and uid != 0:
        user = pwd.getpwuid(uid)
        os.initgroups(user.pw_name, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(uid)
        os.environ.update(HOME=user.pw_dir, USER=user.pw_name, LOGNAME=user.pw_name)
        os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
        for variable in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
            os.environ.pop(variable, None)


def run() -> int:
    if not WINDOWS:
        _become_user()
    GLib.set_application_name("CoCleaner")
    if not Gtk.init_check():
        print("No display. For the command line, see: cocleaner --help", file=sys.stderr)
        return 1
    Adw.init()
    settings = Context().settings
    if WINDOWS and settings.low_memory:
        monitor.set_enabled(Context(), True)  # an update may have ended it
    app = Application()
    code = app.run([])
    if app.updated:
        updater.restart()
    return code

from __future__ import annotations

import os

from gi.repository import Adw, Gdk, GLib, Gtk

from ..core.models import total_size
from ..core.sizes import human
from ..platform import TO_TRASH, WINDOWS, Context, apps, helper, memory
from .common import (
    Working, confirm, count, dim, group, in_background, name, page, result_page, row, tell,
)
from . import compat


def app_icon(app, size: int = 32) -> Gtk.Image:
    if WINDOWS and not app.icon.lower().endswith(".png"):
        image = _windows_icon(app.icon, size)
    elif os.path.isabs(app.icon) and os.path.exists(app.icon):
        image = Gtk.Image.new_from_file(app.icon)
    else:
        theme = Gtk.IconTheme.get_for_display(Gtk.Widget.get_display(Gtk.Label()))
        known = app.icon and theme.has_icon(app.icon)
        image = Gtk.Image.new_from_icon_name(app.icon if known else "application-x-executable")
    image.set_pixel_size(size)
    return image


def _windows_icon(source: str, size: int) -> Gtk.Image:
    from ..windows.native import icon_pixels

    size *= 2  # sharp on scaled screens
    pixels = icon_pixels(source, size) if source else None
    if not pixels:
        return Gtk.Image.new_from_icon_name("application-x-executable")
    return Gtk.Image.new_from_paintable(
        Gdk.MemoryTexture.new(size, size, Gdk.MemoryFormat.B8G8R8A8, GLib.Bytes.new(pixels), size * 4)
    )


class UninstallPage(Adw.Bin):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        self.apps: list = []
        self.stop = False
        self.number = 0
        self.loaded = self.busy = False

        self.search = Gtk.SearchEntry(placeholder_text="Search apps", hexpand=True)
        self.search.connect("search-changed", lambda _: self.listing.invalidate_filter())
        self.source = Gtk.DropDown.new_from_strings(list(apps.SOURCES))
        name(self.source, "Show apps from")
        self.source.connect("notify::selected", lambda *_: self.listing.invalidate_filter())
        self.order = Gtk.DropDown.new_from_strings(["By name", "By size"])
        name(self.order, "Sort")
        self.order.connect("notify::selected", lambda *_: self.listing.invalidate_sort())
        tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(tools, f"set_margin_{side}")(10)
        tools.append(self.search)
        picks = Gtk.Box(spacing=8, homogeneous=True)
        picks.append(self.source)
        picks.append(self.order)
        tools.append(picks)

        self.listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listing.add_css_class("navigation-sidebar")
        self.listing.set_filter_func(self._matches)
        self.listing.set_sort_func(self._compare)
        self.listing.set_placeholder(dim("No apps found"))
        self.listing.connect("row-activated", lambda _, line: self._open(line.app))
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left.append(tools)
        left.append(Gtk.ScrolledWindow(child=self.listing, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

        self.detail = Adw.Bin()
        self.split = compat.NavigationSplitView(
            sidebar=compat.NavigationPage(child=left, title="Apps"),
            content=compat.NavigationPage(child=self.detail, title="App"),
            min_sidebar_width=260, max_sidebar_width=340, sidebar_width_fraction=0.4,
        )
        self.set_child(self.split)
        self._empty()

    def _empty(self) -> None:
        self.detail.set_child(
            Adw.StatusPage(
                icon_name="user-trash-symbolic", title="Pick an app",
                description="You see everything that goes before it is removed",
            )
        )

    def focus_search(self) -> None:
        self.split.set_show_content(False)
        self.search.grab_focus()

    def rescan(self) -> None:
        if self.busy:
            return
        self.loaded = True
        self.number += 1
        number = self.number

        def done(found, error):
            if number != self.number:
                return
            if error:
                self.window.toast(f"Could not list apps: {error}")
                return
            self.apps = found
            compat.remove_all(self.listing)
            for app in found:
                line = row(app.name, app.about)
                line.set_title_lines(1)
                line.set_subtitle_lines(1)
                line.add_prefix(app_icon(app))
                if app.size:
                    line.add_suffix(dim(human(app.size)))
                line.set_activatable(True)
                line.app = app
                self.listing.append(line)

        in_background(lambda: apps.list_apps(Context()), done)

    def _matches(self, line) -> bool:
        source = list(apps.SOURCES.values())[self.source.get_selected()]
        text = self.search.get_text().lower().strip()
        app = line.app
        return (not source or app.source == source) and (text in app.name.lower() or text in app.ident.lower())

    def _compare(self, a, b) -> int:
        if self.order.get_selected() == 1:
            return (b.app.size or 0) - (a.app.size or 0)
        return (a.app.name.lower() > b.app.name.lower()) - (a.app.name.lower() < b.app.name.lower())

    # ------------------------------------------------------------ one app

    def _open(self, app) -> None:
        if self.busy:
            return
        self.current = app
        spinner = Working()
        spinner.say(f"Checking {app.name}…", "Nothing is changed")
        self.detail.set_child(spinner)
        self.split.set_show_content(True)

        def work():
            ctx = Context()
            return apps.make_plan(ctx, app), *apps.find_data(ctx, app, self.apps)

        def done(found, error):
            if self.current is not app or self.busy:
                return
            if error:
                self._empty()
                tell(self.window, f"Could not check {app.name}", str(error))
            else:
                self._show(app, *found)

        in_background(work, done)

    def _back_button(self) -> Gtk.Widget:
        button = Gtk.Button(label="All apps", halign=Gtk.Align.START)
        button.connect("clicked", lambda _: self.split.set_show_content(False))
        self.split.bind_property("collapsed", button, "visible", 2)  # 2 = SYNC_CREATE
        return button

    def _show(self, app, plan, sure, maybe) -> None:
        head = Gtk.Box(spacing=16)
        head.append(app_icon(app, 64))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        title = Gtk.Label(label=app.name, xalign=0, wrap=True)
        title.add_css_class("title-2")
        words.append(title)
        about = dim(app.about)
        about.set_xalign(0)
        about.set_wrap(True)
        words.append(about)
        head.append(words)
        children: list[Gtk.Widget] = [self._back_button(), head]

        if plan.blocked:
            stop = group("Cannot be removed")
            stop.add(row(plan.blocked))
            children.append(stop)
            self.detail.set_child(page(*children))
            return

        going = group("Will be removed")
        if app.source == "apt":
            for package in plan.packages:
                going.add(row(package, "Package"))
        elif app.source in ("snap", "flatpak", "desktop", "store"):
            line = row(app.name if WINDOWS else app.ident, app.about)
            if app.size:
                line.add_suffix(dim(human(app.size)))
            going.add(line)
        for item in app.files:
            line = row(item.label, str(item.paths[0].parent))
            line.add_suffix(dim(human(item.size)))
            going.add(line)
        if app.source not in ("data",):
            children.append(going)
        logins = apps.sign_out_warning(Context(), app, [*sure, *maybe])
        if plan.warnings or logins:
            notes = group("Please note")
            for warning in [w for w in (logins, *plan.warnings) if w]:
                line = row(warning)
                line.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
                notes.add(line)
            children.append(notes)

        picked = {i.key for i in sure if not i.blocked}
        everything = {i.key: i for i in [*sure, *maybe]}

        def toggled(box, key):
            (picked.add if box.get_active() else picked.discard)(key)

        for heading, text, items in (
            ("App data", "Settings and files this app made, possibly with saved logins", sure),
            ("Might belong to this app", "Tick only what you recognise", maybe),
        ):
            if not items:
                continue
            section = group(heading, text)
            for item in items:
                line = row(item.label, item.blocked)
                box = Gtk.CheckButton(active=item.key in picked, sensitive=not item.blocked, valign=Gtk.Align.CENTER)
                name(box, f"Remove {item.label}")
                box.connect("toggled", toggled, item.key)
                line.add_prefix(box)
                line.set_activatable_widget(box)
                line.add_suffix(dim(human(item.size)))
                section.add(line)
            children.append(section)

        button = Gtk.Button(label="Uninstall…", halign=Gtk.Align.END)
        button.add_css_class("destructive-action")
        button.add_css_class("pill")
        button.connect("clicked", lambda _: self._ask(app, plan, [everything[k] for k in picked]))
        children.append(button)
        self.detail.set_child(page(*children))

    def _ask(self, app, plan, data) -> None:
        lines = []
        if len(plan.packages) > 1:
            lines.append("Packages: " + ", ".join(plan.packages) + ".")
        logins = apps.sign_out_warning(Context(), app, data)
        if logins:
            lines.append(f"⚠ {logins}.")
        lines += [f"{w}." for w in plan.warnings]
        if data:
            lines.append(f"App data: {count(len(data))}, {human(total_size(data))}.")
        if memory.running(Context(), app):
            lines.append(f"{app.name} is running. Save your work, it will be closed.")
        extra = None
        permanent = Gtk.CheckButton(label="Delete app data permanently")
        if data or app.files:
            trash = Gtk.CheckButton(label=f"Move app data {TO_TRASH}", active=True)
            permanent.set_group(trash)
            extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            extra.append(trash)
            extra.append(permanent)
        confirm(
            self.window, f"Uninstall {app.name}?", "\n\n".join(lines), "Uninstall",
            lambda: self._run(app, plan, data, permanent.get_active()), extra,
        )

    def _run(self, app, plan, data, permanent: bool, force: bool = False) -> None:
        self.busy = True
        self.stop = False
        if app.source == "desktop":  # its own uninstaller does the work
            spinner = Working(lambda: setattr(self, "stop", True))
            spinner.button.set_label("Stop waiting")
            spinner.say(f"Waiting for the uninstaller of {app.name}…", "Follow its steps. Data is removed only after the app is gone")
        else:
            spinner = Working()
            spinner.say(f"Removing {app.name}…", "This step cannot be stopped safely")
        self.detail.set_child(spinner)

        def work():
            ctx = Context()
            ctx.cancelled = lambda: self.stop
            left = memory.close(ctx, memory.running(ctx, app), force=force, wait=8)
            if left:
                return None
            return apps.uninstall(ctx, app, plan, data, permanent, helper.client(ctx))

        def done(report, error):
            self.busy = False
            if error:
                self._open(app)
                if isinstance(error, helper.Cancelled):
                    self.window.toast(str(error))
                else:
                    tell(self.window, f"Could not remove {app.name}", str(error))
                return
            if report is None:
                self._open(app)
                confirm(
                    self.window, f"{app.name} is still running",
                    "It did not close by itself. Forcing it to quit loses unsaved work.",
                    "Force quit and uninstall", lambda: self._run(app, plan, data, permanent, True),
                )
                return
            self._finished(app, report)

        in_background(work, done)

    def _finished(self, app, report) -> None:
        self.rescan()

        def done(found, _error):
            lines = []
            if report.trashed:
                lines.append(f"{human(report.trashed)} moved {TO_TRASH}. Empty it to free the space.")
            left = [i for items in found or ([], []) for i in items]
            if left:
                lines.append("Still on disk: " + ", ".join(i.label for i in left))
            skipped = [(i.label, why) for _, i, why in report.skipped]
            buttons = [("Done", self._done)]
            if left:
                buttons.append(("Review what is left", lambda: self._leftovers(app, left)))
            self.detail.set_child(result_page(f"{app.name} removed", lines, skipped, buttons))

        in_background(lambda: apps.find_data(Context(), app, self.apps), done)

    def _leftovers(self, app, left) -> None:
        """The same page again, with only data to remove."""
        rest = apps.leftovers_of(app)
        plan = apps.make_plan(Context(), rest)
        self.current = rest
        self._show(rest, plan, [], left)

    def _done(self) -> None:
        self._empty()
        self.split.set_show_content(False)
        self.window.clean.rescan()

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from .. import helper, memory
from ..apps import list_apps
from ..core.context import Context, target_uid
from ..core.sizes import human
from .common import confirm, dim, group, in_background, name, page, row

SHOWN = 15


class MemoryPage(Adw.Bin):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        self.apps = None
        self.rows: dict[str, Adw.ActionRow] = {}
        self.groups: dict[str, memory.Group] = {}
        self.hover = self.loading = False

        use = group("In use", "Ubuntu keeps recent files in spare memory, so look at what is available")
        self.ram, self.ram_bar = self._meter("Memory")
        self.swap, self.swap_bar = self._meter("Swap")
        use.add(self.ram)
        use.add(self.swap)

        heading = group("Apps")
        self.listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.listing.add_css_class("boxed-list")
        self.listing.set_sort_func(lambda a, b: (a.memory < b.memory) - (a.memory > b.memory))
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: setattr(self, "hover", True))
        motion.connect("leave", lambda *_: setattr(self, "hover", False))
        self.listing.add_controller(motion)
        heading.add(self.listing)

        self.advanced = group("Advanced", "Rarely useful. Both need your password")
        for title, text, op in (
            ("Clear swap", "Moves swapped data back into memory", "clear-swap"),
            ("Drop file cache", "Frees cached files. Does not speed up the system", "drop-cache"),
        ):
            line = row(title, text)
            button = Gtk.Button(label="Run…", valign=Gtk.Align.CENTER)
            name(button, title)
            button.connect("clicked", lambda _, t=title, o=op: self._advanced(t, o))
            line.add_suffix(button)
            self.advanced.add(line)
        self.set_child(page(use, heading, self.advanced))
        GLib.timeout_add_seconds(2, self._tick)

    @staticmethod
    def _meter(title: str):
        line = row(title)
        bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=180)
        name(bar, f"{title} in use")
        line.add_suffix(bar)
        return line, bar

    def _tick(self) -> bool:
        if self.get_mapped():
            self.refresh()
        return True

    def refresh(self) -> None:
        if self.loading:
            return
        self.loading = True

        def work():
            ctx = Context()
            if self.apps is None:
                self.apps = list_apps(ctx)
            return memory.totals(ctx), memory.group(memory.processes(ctx), target_uid(), self.apps)[:SHOWN], ctx.settings.expert

        def done(found, error):
            self.loading = False
            if not error:
                self._show(*found)

        in_background(work, done)

    def _show(self, now, groups, expert: bool) -> None:
        self.advanced.set_visible(expert)
        used = now["total"] - now["available"]
        self.ram.set_subtitle(f"{human(used)} used · {human(now['available'])} available")
        self.ram_bar.set_fraction(used / max(now["total"], 1))
        swapped = now["swap_total"] - now["swap_free"]
        self.swap.set_subtitle(f"{human(swapped)} of {human(now['swap_total'])}" if now["swap_total"] else "Not used")
        self.swap_bar.set_fraction(swapped / max(now["swap_total"], 1))

        self.groups = {g.name: g for g in groups}
        for gone in [n for n in self.rows if n not in self.groups]:
            self.listing.remove(self.rows.pop(gone))
        for entry in groups:
            line = self.rows.get(entry.name)
            if line is None:
                line = self._app_row(entry)
            line.memory = entry.memory
            line.size.set_label(human(entry.memory))
        # Never move a Close button away from the pointer or the keyboard.
        if not self.hover and self.listing.get_focus_child() is None:
            self.listing.invalidate_sort()

    def _app_row(self, entry: memory.Group) -> Adw.ActionRow:
        other_user = entry.known and any(p.uid != target_uid() for p in entry.processes)
        why = "Runs as another user" if other_user else "System"
        line = row(entry.name, "" if entry.closable else why)
        line.memory = entry.memory
        line.size = dim("")
        line.add_suffix(line.size)
        if entry.closable:
            button = Gtk.Button(label="Close", valign=Gtk.Align.CENTER)
            name(button, f"Close {entry.name}")
            button.connect("clicked", lambda _: self._ask(entry.name))
            line.add_suffix(button)
        else:
            lock = Gtk.Image(icon_name="changes-prevent-symbolic", tooltip_text="Cannot be closed here")
            line.add_suffix(lock)
        self.rows[entry.name] = line
        self.listing.append(line)
        return line

    def _ask(self, title: str) -> None:
        entry = self.groups.get(title)
        if entry:
            confirm(
                self.window, f"Close {title}?", "Unsaved work in it may be lost.", "Close",
                lambda: self._close(entry, False),
            )

    def _close(self, entry: memory.Group, force: bool) -> None:
        before = memory.totals(Context())["available"]

        def done(left, error):
            if error:
                self.window.toast(f"Could not close {entry.name}: {error}")
            elif left:
                confirm(
                    self.window, f"{entry.name} is still running",
                    "It may be asking you to save. Forcing it to quit loses unsaved work.",
                    "Force quit", lambda: self._close(entry, True),
                )
            else:
                gain = memory.totals(Context())["available"] - before
                self.window.toast(f"{entry.name} closed" + (f", {human(gain)} more available" if gain > 0 else ""))
            self.refresh()

        in_background(lambda: memory.close(Context(), entry.processes, force), done)

    def _advanced(self, title: str, op: str) -> None:
        problem = memory.swap_problem(Context()) if op == "clear-swap" else ""
        if problem:
            self.window.toast(f"Not possible now: {problem}")
            return
        text = {
            "clear-swap": "The system may be slow until this is done.",
            "drop-cache": "Apps may be slower for a while, because files are read from disk again.",
        }[op]
        before = memory.totals(Context())["available"]

        def done(outcome, error):
            problem = str(error) if error else outcome.get(("memory", op), "no answer")
            gain = memory.totals(Context())["available"] - before
            change = f"{'+' if gain >= 0 else '-'}{human(abs(gain))} available"
            self.window.toast(problem or f"Done, {change}")
            self.refresh()

        def work():
            return helper.client(Context())([{"type": "memory", "op": op}])

        confirm(self.window, f"{title}?", text, title, lambda: in_background(work, done))

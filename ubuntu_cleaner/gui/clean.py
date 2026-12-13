from __future__ import annotations

from gi.repository import Adw, Gio, Gtk

from .. import helper
from ..core.cleaner import clean
from ..core.context import Context
from ..core.models import SIGN_OUT, Method, Risk, total_size
from ..core.scanner import Result, scan
from ..core.sizes import human
from ..rules import all_rules
from .common import Working, confirm, count, dim, group, icon_button, in_background, name, page, result_page, row, tell, ui

GROUPS = ("Your files", "Developer caches", "System", "Leftovers")
SHOWN = 200  # item rows per rule; the rest follow the rule's own tick


class CleanPage(Gtk.Stack):
    def __init__(self, window) -> None:
        super().__init__(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.window = window
        self.results: list[Result] = []
        self.picked: dict[str, set[str]] = {}
        self.rows: dict[str, Adw.ExpanderRow] = {}
        self.busy = False
        self.scan_number = 0
        self.stop = False

        self.working = Working()
        self.add_named(self.working, "scanning")
        self.progress = Working(self._cancel)
        self.add_named(self.progress, "cleaning")

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.summary = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.button = Gtk.Button(label="Clean…", valign=Gtk.Align.CENTER)
        self.button.add_css_class("destructive-action")
        self.button.connect("clicked", lambda _: self._ask())
        bar = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=16, margin_end=16)
        bar.append(self.summary)
        bar.append(self.button)
        view = Adw.ToolbarView(content=self.list_box, bottom_bar_style=Adw.ToolbarStyle.RAISED)
        view.add_bottom_bar(bar)
        self.add_named(view, "list")

    # ------------------------------------------------------------ scanning

    def rescan(self) -> None:
        if self.busy:
            return
        self.scan_number += 1
        number = self.scan_number
        self.working.say("Looking for things to clean…", "Nothing is changed")
        self.set_visible_child_name("scanning")

        def work():
            ctx = Context()
            rules = [r for r in all_rules() if ctx.settings.expert or r.risk is not Risk.EXPERT]
            results = []
            for rule in rules:
                ui(self.working.say, f"Checking {rule.title.lower()}…", "Nothing is changed")
                results += scan(ctx, [rule])
            return results

        def done(results, error):
            if number != self.scan_number or self.busy:
                return
            self.results = results or []
            self.picked = {
                r.rule.id: {i.key for i in r.items if not i.blocked} if r.rule.risk is Risk.SAFE else set()
                for r in self.results
            }
            self._build()
            self.window.overview.show_results(self.results)
            if error:
                self.window.toast(f"Scan failed: {error}")

        in_background(work, done)

    def _build(self) -> None:
        while child := self.list_box.get_first_child():
            self.list_box.remove(child)
        self.rows = {}
        sections = []
        for title in GROUPS:
            found = [r for r in self.results if r.rule.group == title and (r.items or r.error)]
            found.sort(key=lambda r: total_size(r.items), reverse=True)
            if found:
                section = group(title)
                for result in found:
                    section.add(self._rule_row(result))
                sections.append(section)
        if sections:
            self.list_box.append(page(*sections))
        else:
            self.list_box.append(
                Adw.StatusPage(icon_name="object-select-symbolic", title="Nothing to clean", vexpand=True)
            )
        self._update()
        self.set_visible_child_name("list")

    def _rule_row(self, result: Result) -> Gtk.Widget:
        rule = result.rule
        if result.error:
            return row(rule.title, result.error)
        line = row(rule.title, rule.effect[:1].upper() + rule.effect[1:], Adw.ExpanderRow)
        self.rows[rule.id] = line
        free = [i for i in result.items if not i.blocked]
        check = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=bool(free))
        name(check, f"Select {rule.title}")
        line.add_prefix(check)

        if rule.signs_out:
            logins = Gtk.Label(label="Sign-out", valign=Gtk.Align.CENTER, tooltip_text=SIGN_OUT)
            for style in ("caption", "risk", "review"):
                logins.add_css_class(style)
            line.add_suffix(logins)
        risk = Gtk.Label(label=rule.risk.value.capitalize(), valign=Gtk.Align.CENTER)
        risk.add_css_class("caption")
        risk.add_css_class("risk")
        risk.add_css_class(rule.risk.value)
        line.add_suffix(risk)
        sized = any(i.size is not None for i in result.items)
        line.add_suffix(dim(human(total_size(result.items)) if sized else count(len(result.items))))

        picked = self.picked[rule.id]
        boxes: list[tuple[str, Gtk.CheckButton]] = []
        quiet = [False]  # true while we set ticks ourselves

        def sync():
            quiet[0] = True
            check.set_active(bool(picked) and len(picked) == len(free))
            check.set_inconsistent(0 < len(picked) < len(free))
            for key, box in boxes:
                box.set_active(key in picked)
            quiet[0] = False
            self._update()

        def rule_toggled(_):
            if not quiet[0]:
                everything = len(picked) == len(free)
                picked.clear()
                if not everything:
                    picked.update(i.key for i in free)
                sync()

        def item_toggled(box, key):
            if not quiet[0]:
                (picked.add if box.get_active() else picked.discard)(key)
                sync()

        def fill(*_):
            """Item rows are made when first opened: there can be hundreds."""
            if boxes or not line.get_expanded():
                return
            for item in result.items[:SHOWN]:
                entry = row(item.label, item.blocked or item.note)
                box = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=not item.blocked)
                box.set_active(item.key in picked)
                name(box, f"Select {item.label}")
                box.connect("toggled", item_toggled, item.key)
                entry.add_prefix(box)
                entry.set_activatable_widget(box)
                if item.size is not None:
                    entry.add_suffix(dim(human(item.size)))
                if item.paths:
                    entry.add_suffix(
                        icon_button("folder-open-symbolic", "Open folder", lambda p=item.paths[0]: self._open(p))
                    )
                line.add_row(entry)
                boxes.append((item.key, box))
            if len(result.items) > SHOWN:
                line.add_row(row(f"and {len(result.items) - SHOWN} more", "They follow the tick of the group"))

        check.connect("toggled", rule_toggled)
        line.connect("notify::expanded", fill)
        sync()
        return line

    def _open(self, path) -> None:
        launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(path)))
        launcher.open_containing_folder(self.window, None, None)

    def reveal(self, rule_id: str) -> None:
        line = self.rows.get(rule_id)
        if line:
            line.set_expanded(True)
            line.grab_focus()

    # ------------------------------------------------------------ cleaning

    def _selected(self):
        chosen = []
        for result in self.results:
            items = [i for i in result.items if i.key in self.picked.get(result.rule.id, ())]
            if items:
                chosen.append((result.rule, items))
        return chosen

    def _update(self) -> None:
        chosen = self._selected()
        items = [i for _, found in chosen for i in found]
        text = f"{len(items)} selected · {human(total_size(items))}" if items else "Nothing selected"
        if any(rule.needs_root for rule, _ in chosen):
            text += " · needs password"
        self.summary.set_label(text)
        self.button.set_sensitive(bool(items))

    def _ask(self) -> None:
        chosen = self._selected()
        items = [i for _, found in chosen for i in found]
        trash = [i for rule, found in chosen if rule.method is Method.TRASH for i in found]
        delete = [i for rule, found in chosen if rule.method is not Method.TRASH for i in found]
        lines = []
        if delete:
            lines.append(f"{count(len(delete))} ({human(total_size(delete))}) will be deleted permanently.")
        if trash:
            lines.append(f"{count(len(trash))} ({human(total_size(trash))}) will be moved to Trash.")
        lines += [f"{i.label}: {i.note}." for _, found in chosen for i in found if "may also delete" in i.note][:8]
        logins = [rule.title for rule, _ in chosen if rule.signs_out]
        if logins:
            lines.append(f"⚠ {SIGN_OUT} Affects: {', '.join(logins)}.")
        lines.append("Includes: " + ", ".join(rule.title for rule, _ in chosen) + ".")
        verb = f"Delete {human(total_size(delete))}" if delete else "Move to Trash"
        confirm(self.window, f"Clean {count(len(items))}?", "\n\n".join(lines), verb, lambda: self._run(chosen))

    def _cancel(self) -> None:
        self.stop = True
        self.progress.say("Stopping after the current item…")

    def _run(self, chosen) -> None:
        wanted = {rule.id: {i.key for i in items} for rule, items in chosen}
        rules = [rule for rule, _ in chosen]
        self.busy, self.stop = True, False
        self.progress.say("Cleaning…")
        self.set_visible_child_name("cleaning")

        def work():
            ctx = Context()  # a fresh look: things may have changed since the scan
            ctx.cancelled = lambda: self.stop
            fresh = [
                (r.rule, [i for i in r.items if i.key in wanted[r.rule.id]]) for r in scan(ctx, rules)
            ]
            say = lambda text: ui(self.progress.say, f"{text}…")
            return clean(ctx, fresh, helper.client(ctx, say), say)

        def done(report, error):
            self.busy = False
            if isinstance(error, helper.Cancelled):
                self.set_visible_child_name("list")
                self.window.toast(str(error))
                return
            if error:
                self.set_visible_child_name("list")
                tell(self.window, "Cleaning stopped", str(error))
                self.rescan()
                return
            lines = []
            if report.trashed:
                lines.append(f"{human(report.trashed)} moved to Trash. Empty it to free the space.")
            if report.skipped:
                lines.append(f"Left alone: {count(len(report.skipped))}.")
            skipped = [(i.label, why) for _, i, why in report.skipped]
            old = self.get_child_by_name("result")
            if old:
                self.remove(old)
            buttons = [("Done", self.rescan), ("History", lambda: self.window.go("history"))]
            self.add_named(result_page(f"Freed {human(report.freed)}", lines, skipped, buttons), "result")
            self.set_visible_child_name("result")

        in_background(work, done)

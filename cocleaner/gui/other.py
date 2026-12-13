"""Overview, History and Preferences."""

from __future__ import annotations

import shutil
from pathlib import Path

from gi.repository import Adw, Gtk

from ..core import history
from ..core.models import Risk, total_size
from ..core.sizes import human
from ..platform import TO_TRASH, TRASH, WINDOWS, Context, memory, monitor, open_trash
from .common import dim, group, icon_button, name, page, row


class OverviewPage(Adw.Bin):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        self.title = Gtk.Label(label="Scanning…", xalign=0, wrap=True)
        self.title.add_css_class("title-1")
        self.more = dim("Nothing is changed")
        self.more.set_xalign(0)
        self.more.set_wrap(True)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        words.append(self.title)
        words.append(self.more)
        self.review = Gtk.Button(label="Review", valign=Gtk.Align.CENTER, sensitive=False)
        self.review.add_css_class("suggested-action")
        self.review.add_css_class("pill")
        self.review.connect("clicked", lambda _: window.go("clean"))
        head = Gtk.Box(spacing=16)
        head.append(words)
        head.append(self.review)

        usage = group("This computer")
        self.bars = {}
        for title in ("Disk", "Memory"):
            line = row(title)
            bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=180)
            name(bar, f"{title} in use")
            line.add_suffix(bar)
            usage.add(line)
            self.bars[title] = (line, bar)
        self.largest = group("Largest items")
        self.largest_rows: list[Gtk.Widget] = []
        self.largest.set_visible(False)
        self.set_child(page(head, usage, self.largest))
        self.refresh()

    def refresh(self) -> None:
        ctx = Context()
        disk = shutil.disk_usage(ctx.home)
        now = memory.totals(ctx)
        for title, used, total in (
            ("Disk", disk.used, disk.total),
            ("Memory", now["total"] - now["available"], now["total"]),
        ):
            line, bar = self.bars[title]
            line.set_subtitle(f"{human(used)} of {human(total)}")
            bar.set_fraction(used / max(total, 1))

    def show_results(self, results) -> None:
        self.refresh()

        def size(risk):
            return total_size([i for r in results if r.rule.risk is risk for i in r.items if not i.blocked])

        self.title.set_label(f"{human(size(Risk.SAFE))} safe to clean")
        self.more.set_label(f"{human(size(Risk.REVIEW))} more needs your review")
        self.review.set_sensitive(True)
        for old in self.largest_rows:
            self.largest.remove(old)
        self.largest_rows = []
        items = [(r.rule, i) for r in results for i in r.items if i.size and r.rule.risk is not Risk.EXPERT]
        for rule, item in sorted(items, key=lambda pair: pair[1].size, reverse=True)[:6]:
            line = row(item.label, rule.title)
            line.add_suffix(dim(human(item.size)))
            line.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            line.set_activatable(True)
            line.connect("activated", lambda _, rid=rule.id: self._jump(rid))
            self.largest.add(line)
            self.largest_rows.append(line)
        self.largest.set_visible(bool(self.largest_rows))

    def _jump(self, rule_id: str) -> None:
        self.window.go("clean")
        self.window.clean.reveal(rule_id)


class HistoryPage(Adw.Bin):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window

    def refresh(self) -> None:
        entries = history.read(Context())[::-1][:300]
        if not entries:
            self.set_child(Adw.StatusPage(icon_name="document-open-recent-symbolic", title="Nothing cleaned yet"))
            return
        bar = Gtk.Box(spacing=12, halign=Gtk.Align.END)
        for text, action in ((f"Open {TRASH}", open_trash), ("Export log…", self._export)):
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _, act=action: act())
            bar.append(button)
        sections, day, section = [bar], None, None
        for entry in entries:
            date, _, clock = str(entry.get("time", "")).partition("T")
            if date != day:
                day, section = date, group(date)
                sections.append(section)
            paths = entry.get("paths", [])
            verb = f"moved {TO_TRASH}" if entry.get("method") == "trash" else "removed"
            text = f"{clock} · {len(paths)} {verb}"
            if entry.get("failed"):
                text += f" · {entry['failed']} left alone"
            line = row(str(entry.get("title") or entry.get("rule")), text, Adw.ExpanderRow)
            line.add_suffix(dim(human(entry.get("bytes"))))
            for path in paths[:50]:
                line.add_row(row(str(path)))
            if len(paths) > 50:
                line.add_row(row(f"and {len(paths) - 50} more"))
            section.add(line)
        self.set_child(page(*sections))

    def _export(self) -> None:
        dialog = Gtk.FileDialog(initial_name="cocleaner-log.txt")

        def chosen(_, result):
            try:
                target = dialog.save_finish(result)
            except Exception:  # noqa: BLE001 - the dialog was closed
                return
            lines = []
            for entry in history.read(Context()):
                lines.append(f"{entry.get('time')}  {entry.get('title') or entry.get('rule')}  {human(entry.get('bytes'))}")
                lines += [f"    {p}" for p in entry.get("paths", [])]
            try:
                Path(target.get_path()).write_text("\n".join(lines) + "\n", encoding="utf-8")
                self.window.toast("Log saved")
            except (OSError, TypeError) as exc:  # no path: a network location
                self.window.toast(f"Could not save: {exc}")

        dialog.save(self.window, None, chosen)


def preferences(window) -> Adw.PreferencesDialog:
    ctx = Context()
    settings = ctx.settings
    dialog = Adw.PreferencesDialog()
    sheet = Adw.PreferencesPage()
    dialog.add(sheet)

    def keep(field: str, value) -> None:
        setattr(settings, field, value)
        settings.save(ctx.home)

    def spin(title, field, low, high, step, text=""):
        line = Adw.SpinRow.new_with_range(low, high, step)
        line.set_title(title)
        line.set_subtitle(text)
        line.set_value(getattr(settings, field))
        line.connect("notify::value", lambda l, _: keep(field, int(l.get_value())))
        return line

    cleaning = group("Cleaning")
    expert = Adw.SwitchRow(title="Show Expert items", subtitle="For people who know what each one does")
    expert.set_active(settings.expert)
    expert.connect("notify::active", lambda l, _: keep("expert", l.get_active()))
    cleaning.add(expert)
    cleaning.add(spin("Temp files older than", "temp_days", 1, 365, 1, "Days"))
    if not WINDOWS:  # Windows limits the size of its logs itself
        cleaning.add(spin("Keep journal logs up to", "journal_mb", 50, 10000, 50, "MB"))
    sheet.add(cleaning)

    alert = group("Memory")
    switch = Adw.SwitchRow(title="Low memory alert", subtitle="Also works while this window is closed")
    switch.set_active(settings.low_memory)

    def alert_changed(line, _):
        keep("low_memory", line.get_active())
        try:
            monitor.set_enabled(ctx, line.get_active())
        except OSError as exc:
            window.toast(f"Could not start the alert: {exc}")

    switch.connect("notify::active", alert_changed)
    alert.add(switch)
    alert.add(spin("Alert when available memory is below", "low_memory_mb", 256, 64000, 256, "MB"))
    sheet.add(alert)

    updates = group("Updates")
    look = Adw.SwitchRow(title="Check for updates", subtitle="Asks GitHub once a day. Nothing is installed without you")
    look.set_active(settings.check_updates)
    look.connect("notify::active", lambda l, _: keep("check_updates", l.get_active()))
    updates.add(look)
    sheet.add(updates)

    never = group("Folders never to touch")
    listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    listing.add_css_class("boxed-list")
    listing.set_placeholder(dim("None"))

    def fill() -> None:
        listing.remove_all()
        for path in settings.exclude:
            line = row(path)
            line.add_suffix(icon_button("list-remove-symbolic", f"Remove {path}", lambda p=path: drop(p)))
            listing.append(line)

    def drop(path: str) -> None:
        keep("exclude", [p for p in settings.exclude if p != path])
        fill()

    def add() -> None:
        chooser = Gtk.FileDialog()

        def chosen(_, result):
            try:
                path = chooser.select_folder_finish(result).get_path()
            except Exception:  # noqa: BLE001 - the dialog was closed
                return
            if path and path not in settings.exclude:
                keep("exclude", [*settings.exclude, path])
                fill()

        chooser.select_folder(window, None, chosen)

    never.set_header_suffix(icon_button("list-add-symbolic", "Add folder", add))
    never.add(listing)
    fill()
    sheet.add(never)
    dialog.connect("closed", lambda _: window.clean.rescan())
    return dialog

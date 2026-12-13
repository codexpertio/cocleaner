from __future__ import annotations

import threading

from gi.repository import Adw, GLib, Gtk


def in_background(work, done) -> None:
    """Run work() in a thread, then done(result, error) in the main loop."""

    def run():
        try:
            result, error = work(), None
        except Exception as exc:  # noqa: BLE001 - handed to the caller
            result, error = None, exc
        ui(done, result, error)

    threading.Thread(target=run, daemon=True).start()


def ui(function, *args) -> None:
    """Call a function in the main loop from a worker thread.

    Not at idle priority: where drawing is slow, a spinner keeps the loop busy
    and idle callbacks would never run.
    """
    GLib.idle_add(lambda: function(*args) and False, priority=GLib.PRIORITY_DEFAULT)


def row(title: str, subtitle: str = "", kind=Adw.ActionRow):
    """A row for text we did not write, so markup in it is never parsed."""
    new = kind()
    new.set_use_markup(False)
    new.set_title(title)
    if subtitle:
        new.set_subtitle(subtitle)
    return new


def count(number: int) -> str:
    return f"{number} item" if number == 1 else f"{number} items"


def dim(text: str) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.add_css_class("dim-label")
    label.add_css_class("numeric")
    return label


def name(widget: Gtk.Widget, text: str) -> None:
    """Label for screen readers, shown as a tooltip too where it helps."""
    widget.update_property([Gtk.AccessibleProperty.LABEL], [text])


def icon_button(icon: str, text: str, action) -> Gtk.Button:
    button = Gtk.Button(icon_name=icon, tooltip_text=text, valign=Gtk.Align.CENTER)
    button.add_css_class("flat")
    name(button, text)
    button.connect("clicked", lambda _: action())
    return button


def group(title: str = "", description: str = "") -> Adw.PreferencesGroup:
    return Adw.PreferencesGroup(
        title=GLib.markup_escape_text(title), description=GLib.markup_escape_text(description)
    )


def page(*children: Gtk.Widget) -> Gtk.ScrolledWindow:
    """A scrolling, centred column."""
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=24,
        margin_top=24, margin_bottom=24, margin_start=12, margin_end=12,
    )
    for child in children:
        box.append(child)
    clamp = Adw.Clamp(maximum_size=760, child=box)
    return Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)


def confirm(parent, heading: str, body: str, verb: str, action, extra: Gtk.Widget | None = None) -> None:
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("go", verb)
    dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")
    if extra:
        dialog.set_extra_child(extra)
    dialog.connect("response", lambda _, answer: action() if answer == "go" else None)
    dialog.present(parent)


def tell(parent, heading: str, body: str) -> None:
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("close", "Close")
    dialog.present(parent)


class Working(Gtk.Box):
    """Spinner, what is happening, and an optional cancel button."""

    def __init__(self, cancel=None) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL, spacing=18,
            valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, vexpand=True,
        )
        self.append(Gtk.Spinner(spinning=True, width_request=48, height_request=48))
        self.label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.label.add_css_class("title-4")
        self.append(self.label)
        self.note = dim("")
        self.note.set_wrap(True)
        self.append(self.note)
        self.button = Gtk.Button(label="Cancel", halign=Gtk.Align.CENTER, visible=cancel is not None)
        if cancel:
            self.button.connect("clicked", lambda _: cancel())
        self.append(self.button)

    def say(self, text: str, note: str = "") -> None:
        self.label.set_label(text)
        self.note.set_label(note)


def result_page(title: str, lines: list[str], skipped, buttons) -> Gtk.Widget:
    """What was done, what was not and why."""
    head = Adw.StatusPage(
        icon_name="object-select-symbolic" if not skipped else "dialog-information-symbolic",
        title=GLib.markup_escape_text(title),
        description=GLib.markup_escape_text("\n".join(lines)),
    )
    bar = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
    for text, action in buttons:
        button = Gtk.Button(label=text)
        button.add_css_class("pill")
        button.connect("clicked", lambda _, act=action: act())
        bar.append(button)
    children = [head, bar]
    if skipped:
        listing = group("Not removed")
        for label, reason in skipped[:200]:
            listing.add(row(label, reason))
        children.append(listing)
    return page(*children)

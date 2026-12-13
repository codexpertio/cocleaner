"""Stand-ins for what Ubuntu 22.04 (GTK 4.6, libadwaita 1.1) does not have yet.

Each one is used only when the real widget or call is missing, and offers only
what this app needs from it.
"""

from __future__ import annotations

from gi.repository import Adw, Gio, GLib, GObject, Gtk

# Before libadwaita 1.2, rows and toasts always read their text as markup,
# and the title of a status page never did.
ALWAYS_MARKUP = not hasattr(Adw.PreferencesRow, "set_use_markup")

_open_choosers: set = set()  # a native file chooser must be kept alive


def set_row_text(row, title: str, subtitle: str = "") -> None:
    """Show text as it is, never as markup."""
    if ALWAYS_MARKUP:
        title, subtitle = GLib.markup_escape_text(title), GLib.markup_escape_text(subtitle)
    else:
        row.set_use_markup(False)
    row.set_title(title)
    if subtitle:
        row.set_subtitle(subtitle)


def status_title(text: str) -> str:
    return text if ALWAYS_MARKUP else GLib.markup_escape_text(text)


def toast(text: str) -> Adw.Toast:
    if ALWAYS_MARKUP:
        return Adw.Toast(title=GLib.markup_escape_text(text), timeout=4)
    return Adw.Toast(title=text, use_markup=False, timeout=4)


def add_suffix(row, widget: Gtk.Widget) -> None:
    """ExpanderRow calls this add_action before libadwaita 1.4."""
    (getattr(row, "add_suffix", None) or row.add_action)(widget)


def remove_all(listing: Gtk.ListBox) -> None:
    while line := listing.get_row_at_index(0):
        listing.remove(line)


def load_css(provider: Gtk.CssProvider, css: str) -> None:
    try:
        provider.load_from_data(css, -1)
    except TypeError:  # GTK before 4.10 wants bytes and no length
        provider.load_from_data(css.encode())


# ---------------------------------------------------------------- layout


class _ToolbarView(Gtk.Box):
    def __init__(self, content: Gtk.Widget, bottom_bar_style=None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.header = None
        self.top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.set_vexpand(True)
        for part in (self.top, content, self.bottom):
            self.append(part)

    def add_top_bar(self, bar: Gtk.Widget) -> None:
        if isinstance(bar, Adw.HeaderBar):
            self.header = bar
        self.top.append(bar)

    def add_bottom_bar(self, bar: Gtk.Widget) -> None:
        self.bottom.append(Gtk.Separator())
        self.bottom.append(bar)


class _NavigationPage(Adw.Bin):
    def __init__(self, child: Gtk.Widget, title: str) -> None:
        super().__init__(child=child)
        self.set_title(title)

    def set_title(self, title: str) -> None:
        header = getattr(self.get_child(), "header", None)
        if header:
            header.set_title_widget(Adw.WindowTitle(title=title))


class _SplitView(Adw.Bin):
    """Sidebar and content side by side, one at a time when space is short."""

    collapsed = GObject.Property(type=bool, default=False)

    def __init__(
        self, sidebar, content, min_sidebar_width=180, max_sidebar_width=280,
        sidebar_width_fraction=None, show_content=False,
    ) -> None:
        super().__init__()
        self.side = Adw.Clamp(
            child=sidebar, maximum_size=max_sidebar_width, tightening_threshold=max_sidebar_width
        )
        self.side.set_size_request(min_sidebar_width, -1)
        self.side.set_hexpand(False)  # or a search box inside would widen it
        self.content = content
        content.set_hexpand(True)
        self.leaflet = Adw.Leaflet(transition_type=Adw.LeafletTransitionType.OVER)
        self.leaflet.append(self.side)
        self.leaflet.append(Gtk.Separator()).set_navigatable(False)
        self.leaflet.append(content)
        self.leaflet.bind_property("folded", self, "collapsed", GObject.BindingFlags.SYNC_CREATE)
        self.set_child(self.leaflet)
        self.set_show_content(show_content)

    def set_show_content(self, show: bool) -> None:
        self.leaflet.set_visible_child(self.content if show else self.side)


def add_back_button(split, header: Adw.HeaderBar) -> None:
    """NavigationSplitView adds its own. The stand-in needs one in the header."""
    if not isinstance(split, _SplitView):
        return
    button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back")
    button.update_property([Gtk.AccessibleProperty.LABEL], ["Back"])
    button.connect("clicked", lambda _: split.set_show_content(False))
    split.bind_property("collapsed", button, "visible", GObject.BindingFlags.SYNC_CREATE)
    header.pack_start(button)


class _Banner(Adw.Bin):
    __gsignals__ = {"button-clicked": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, button_label: str) -> None:
        super().__init__()
        self.label = Gtk.Label(hexpand=True, wrap=True, xalign=0)
        self.button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.button.connect("clicked", lambda _: self.emit("button-clicked"))
        self.set_button_label(button_label)
        box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        box.append(self.label)
        box.append(self.button)
        self.revealer = Gtk.Revealer(child=box)
        self.set_child(self.revealer)

    def set_title(self, title: str) -> None:
        self.label.set_label(title)

    def set_button_label(self, text: str | None) -> None:
        self.button.set_label(text or "")
        self.button.set_visible(bool(text))

    def set_revealed(self, revealed: bool) -> None:
        self.revealer.set_reveal_child(revealed)


# ---------------------------------------------------------------- rows


class _SwitchRow(Adw.ActionRow):
    active = GObject.Property(type=bool, default=False)

    def __init__(self, **properties) -> None:
        super().__init__(**properties)
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        switch.bind_property(
            "active", self, "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self.add_suffix(switch)
        self.set_activatable_widget(switch)

    def get_active(self) -> bool:
        return self.active

    def set_active(self, active: bool) -> None:
        self.active = active


class _SpinRow(Adw.ActionRow):
    value = GObject.Property(type=float, default=0, minimum=-1e12, maximum=1e12)

    def __init__(self, low: float, high: float, step: float) -> None:
        super().__init__()
        self.spin = Gtk.SpinButton.new_with_range(low, high, step)
        self.spin.set_valign(Gtk.Align.CENTER)
        self.spin.connect("value-changed", lambda s: setattr(self, "value", s.get_value()))
        self.add_suffix(self.spin)
        self.set_activatable_widget(self.spin)
        self.value = self.spin.get_value()

    @classmethod
    def new_with_range(cls, low: float, high: float, step: float):
        return cls(low, high, step)

    def get_value(self) -> float:
        return self.spin.get_value()

    def set_value(self, value: float) -> None:
        self.spin.set_value(value)


# ---------------------------------------------------------------- dialogs


class _PreferencesDialog(Adw.PreferencesWindow):
    __gsignals__ = {"closed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self) -> None:
        super().__init__(search_enabled=False, modal=True)
        self.connect("close-request", self._closing)

    def _closing(self, _) -> bool:
        # A number typed into a box is otherwise lost: it only counts once
        # the box loses focus, which closing the window does not do.
        focus = self.get_focus()
        box = focus and focus.get_ancestor(Gtk.SpinButton)
        if box:
            box.update()
        self.emit("closed")
        return False

    def present(self, parent: Gtk.Window) -> None:
        self.set_transient_for(parent)
        Gtk.Window.present(self)


class _AlertDialog(Adw.Window):
    __gsignals__ = {"response": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(self, heading: str, body: str) -> None:
        super().__init__(modal=True, resizable=False, default_width=420, title=heading)
        self.buttons: dict[str, Gtk.Button] = {}
        self.default_response = self.close_response = None
        self.answered = False

        self.words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        title = Gtk.Label(label=heading, wrap=True, justify=Gtk.Justification.CENTER)
        title.add_css_class("title-2")
        self.words.append(title)
        self.words.append(Gtk.Label(label=body, wrap=True, max_width_chars=40, justify=Gtk.Justification.CENTER))
        scroll = Gtk.ScrolledWindow(
            child=self.words, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, max_content_height=420,
        )
        self.bar = Gtk.Box(spacing=12, homogeneous=True)
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=24,
            margin_top=24, margin_bottom=18, margin_start=18, margin_end=18,
        )
        box.append(scroll)
        box.append(self.bar)
        self.set_content(box)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        self.connect("close-request", self._closed)

    def add_response(self, response: str, label: str) -> None:
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda _: self._answer(response))
        self.buttons[response] = button
        self.bar.append(button)

    def set_response_appearance(self, response: str, style: str) -> None:
        self.buttons[response].add_css_class(style)

    def set_default_response(self, response: str) -> None:
        self.default_response = response

    def set_close_response(self, response: str) -> None:
        self.close_response = response

    def set_extra_child(self, child: Gtk.Widget) -> None:
        child.set_halign(Gtk.Align.CENTER)
        self.words.append(child)

    def present(self, parent: Gtk.Window) -> None:
        self.set_transient_for(parent)
        Gtk.Window.present(self)
        chosen = self.buttons.get(self.default_response)
        if chosen:
            chosen.grab_focus()

    def _key(self, _controller, key, _code, _state) -> bool:
        if key != 0xFF1B:  # Escape
            return False
        self.close()
        return True

    def _answer(self, response: str) -> None:
        self.answered = True
        self.emit("response", response)
        self.close()

    def _closed(self, _) -> bool:
        if not self.answered and self.close_response:
            self.answered = True
            self.emit("response", self.close_response)
        return False


def about(parent: Gtk.Window, **details) -> None:
    if hasattr(Adw, "AboutDialog"):
        Adw.AboutDialog(**details).present(parent)
        return
    details["program_name"] = details.pop("application_name")
    details["logo_icon_name"] = details.pop("application_icon")
    Gtk.AboutDialog(transient_for=parent, modal=True, **details).present()


def shortcuts(parent: Gtk.Window, entries) -> None:
    """The list of (title, keys) in the system's shortcuts window."""
    if hasattr(Gtk.ShortcutsSection, "add_group"):
        section = Gtk.ShortcutsSection(visible=True)
        listing = Gtk.ShortcutsGroup(title="General")
        for title, keys in entries:
            listing.append(Gtk.ShortcutsShortcut(title=title, accelerator=keys))
        section.append(listing)
        window = Gtk.ShortcutsWindow(transient_for=parent, modal=True)
        window.set_child(section)
    else:  # before GTK 4.14 it can only be filled from a description
        items = "".join(
            f'<child><object class="GtkShortcutsShortcut">'
            f'<property name="title">{GLib.markup_escape_text(title)}</property>'
            f'<property name="accelerator">{GLib.markup_escape_text(keys)}</property>'
            f"</object></child>"
            for title, keys in entries
        )
        window = Gtk.Builder.new_from_string(
            '<interface><object class="GtkShortcutsWindow" id="window"><property name="modal">1</property>'
            '<child><object class="GtkShortcutsSection"><property name="section-name">all</property>'
            '<child><object class="GtkShortcutsGroup"><property name="title">General</property>'
            f"{items}</object></child></object></child></object></interface>",
            -1,
        ).get_object("window")
        window.set_transient_for(parent)
    window.present()


# ---------------------------------------------------------------- opening things


def open_uri(parent: Gtk.Window, uri: str) -> None:
    if hasattr(Gtk, "UriLauncher"):
        Gtk.UriLauncher(uri=uri).launch(parent, None, None)
    else:
        Gtk.show_uri(parent, uri, 0)


def show_in_folder(parent: Gtk.Window, path) -> None:
    if hasattr(Gtk, "FileLauncher"):
        Gtk.FileLauncher(file=Gio.File.new_for_path(str(path))).open_containing_folder(parent, None, None)
    else:
        open_uri(parent, Gio.File.new_for_path(str(path.parent)).get_uri())


def save_file(parent: Gtk.Window, name: str, chosen) -> None:
    """Ask where to save, then call chosen(path). Not called if closed."""
    if hasattr(Gtk, "FileDialog"):
        dialog = Gtk.FileDialog(initial_name=name)
        dialog.save(parent, None, lambda _, result: _picked(dialog.save_finish, result, chosen))
        return
    chooser = _chooser(parent, Gtk.FileChooserAction.SAVE, chosen)
    chooser.set_current_name(name)
    chooser.show()


def pick_folder(parent: Gtk.Window, chosen) -> None:
    """Ask for a folder, then call chosen(path). Not called if closed."""
    if hasattr(Gtk, "FileDialog"):
        dialog = Gtk.FileDialog()
        dialog.select_folder(parent, None, lambda _, result: _picked(dialog.select_folder_finish, result, chosen))
        return
    _chooser(parent, Gtk.FileChooserAction.SELECT_FOLDER, chosen).show()


def _picked(finish, result, chosen) -> None:
    try:
        target = finish(result)
    except Exception:  # noqa: BLE001 - the dialog was closed
        return
    chosen(target.get_path())


def _chooser(parent, action, chosen) -> Gtk.FileChooserNative:
    chooser = Gtk.FileChooserNative(action=action, transient_for=parent, modal=True)

    def answered(_, response):
        _open_choosers.discard(chooser)
        if response == Gtk.ResponseType.ACCEPT:
            chosen(chooser.get_file().get_path())

    chooser.connect("response", answered)
    _open_choosers.add(chooser)
    return chooser


ToolbarView = getattr(Adw, "ToolbarView", _ToolbarView)
NavigationPage = getattr(Adw, "NavigationPage", _NavigationPage)
NavigationSplitView = getattr(Adw, "NavigationSplitView", _SplitView)
Banner = getattr(Adw, "Banner", _Banner)
SwitchRow = getattr(Adw, "SwitchRow", _SwitchRow)
SpinRow = getattr(Adw, "SpinRow", _SpinRow)
PreferencesDialog = getattr(Adw, "PreferencesDialog", _PreferencesDialog)
AlertDialog = getattr(Adw, "AlertDialog", _AlertDialog)
DESTRUCTIVE = Adw.ResponseAppearance.DESTRUCTIVE if hasattr(Adw, "ResponseAppearance") else "destructive-action"
RAISED = Adw.ToolbarStyle.RAISED if hasattr(Adw, "ToolbarStyle") else None

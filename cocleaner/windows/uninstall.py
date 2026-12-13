"""The Uninstall tab."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ..core.models import total_size
from ..core.sizes import human
from . import apps


class UninstallPage(ttk.Frame):
    def __init__(self, window, scale: float) -> None:
        pad = int(14 * scale)
        super().__init__(window.tabs, padding=pad)
        self.window, self.scale = window, scale
        self.apps: list[apps.WinApp] = []
        self.waiting: apps.WinApp | None = None
        self.loaded = False

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Search").pack(side="left")
        self.query = tk.StringVar()
        self.query.trace_add("write", lambda *_: self._show())
        self.search = ttk.Entry(top, textvariable=self.query)
        self.search.pack(side="left", fill="x", expand=True, padx=(pad // 2, 0))

        bottom = ttk.Frame(self)
        bottom.pack(side="bottom", fill="x", pady=(pad, 0))
        self.go = ttk.Button(bottom, text="Uninstall…", command=self.ask)
        self.go.pack(side="right")
        self.stop = ttk.Button(bottom, text="Stop waiting", command=self.stop_waiting)
        self.again = ttk.Button(bottom, text="Refresh", command=self.load)
        self.again.pack(side="right", padx=pad // 2)
        self.status = ttk.Label(bottom)
        self.status.pack(side="left", fill="x", expand=True)
        bottom.bind("<Configure>", lambda e: self.status.configure(wraplength=max(e.width - int(230 * scale), 100)))

        middle = ttk.Frame(self)
        middle.pack(fill="both", expand=True, pady=(pad, 0))
        self.tree = ttk.Treeview(middle, columns=("version", "size", "note"), selectmode="browse")
        for column, text, width, stretch in (
            ("#0", "App", 280, True), ("version", "Version", 110, False),
            ("size", "Size", 90, False), ("note", "Publisher", 260, True),
        ):
            self.tree.heading(column, text=text, anchor="w")
            self.tree.column(column, width=int(width * scale), stretch=stretch, anchor="e" if column == "size" else "w")
        bar = ttk.Scrollbar(middle, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.refresh())

    # ------------------------------------------------------------ the list

    def load(self) -> None:
        if self.window.busy or self.waiting:
            return
        self.status["text"] = "Reading the list of apps…"
        self.window.background(apps.installed, self._loaded)

    def _loaded(self, found, error) -> None:
        self.loaded = True  # also after an error, or the tab would try again forever
        if error:
            self.status["text"] = f"Could not read the list of apps: {error}"
            return
        self.apps = found
        self._show()

    def _show(self) -> None:
        self.tree.delete(*self.tree.get_children())
        wanted = self.query.get().lower().strip()
        for number, app in enumerate(self.apps):
            if wanted in f"{app.name} {app.publisher}".lower():
                size = human(app.size) if app.size else ""
                note = app.blocked or ". ".join(t for t in (app.note, app.publisher) if t)
                self.tree.insert("", "end", str(number), text=app.name, values=(app.version, size, note))
        self.refresh()

    def picked(self) -> apps.WinApp | None:
        chosen = self.tree.selection()
        return self.apps[int(chosen[0])] if chosen else None

    def refresh(self) -> None:
        """Match the buttons and the text to what is going on."""
        app, idle = self.picked(), not self.window.busy and not self.waiting
        self.go.state(["!disabled" if idle and app and not app.blocked else "disabled"])
        self.again.state(["!disabled" if idle else "disabled"])
        if self.waiting:
            self.stop.pack(side="right")
        else:
            self.stop.pack_forget()
        if idle and self.loaded:
            self.status["text"] = app.name if app else f"{len(self.tree.get_children())} apps. Store apps are not listed."

    # ------------------------------------------------------------ uninstalling

    def ask(self) -> None:
        app = self.picked()
        if not app or app.blocked or self.window.busy or self.waiting:
            return
        lines = [
            f"The uninstaller of {app.name} will open. Follow its steps.",
            "Afterwards you can choose what happens to the data it leaves behind.",
        ]
        if app.note:
            lines.insert(0, f"{app.note}.")
        if messagebox.askokcancel(
            f"Uninstall {app.name}?", "\n\n".join(lines), icon="warning", default="cancel", parent=self.window
        ):
            self.window.background(lambda: apps.start_uninstaller(app), lambda _, error: self._started(app, error))

    def _started(self, app: apps.WinApp, error) -> None:
        if error:
            messagebox.showerror("Not uninstalled", str(error), parent=self.window)
            return
        self.waiting = app
        self.status["text"] = f"Waiting for the uninstaller of {app.name} to finish…"
        self.refresh()
        self.after(1000, self._check, app)

    def _check(self, app: apps.WinApp) -> None:
        # Many uninstallers hand over to a copy of themselves, so waiting for the
        # process to end is not enough. The app is gone once Windows stops listing it.
        if self.waiting is not app:
            return
        if apps.is_installed(app) or self.window.busy:
            self.after(1000, self._check, app)
            return
        self.waiting = None

        def work():
            ctx = self.window.context()
            apps.note_uninstall(ctx, app)
            return apps.find_data(ctx, app, apps.installed())

        # A moment for the uninstaller to delete its last files.
        self.after(1500, lambda: self.window.background(work, lambda items, error: self._gone(app, items, error)))
        self.status["text"] = f"{app.name} is uninstalled. Looking for its data…"

    def stop_waiting(self) -> None:
        self.waiting = None
        self.load()

    def _gone(self, app: apps.WinApp, items, error) -> None:
        if error:
            messagebox.showerror(
                "Uninstalled", f"{app.name} is uninstalled, but looking for its data failed: {error}", parent=self.window
            )
        elif items:
            DataDialog(self, app, items)
        else:
            messagebox.showinfo("Uninstalled", f"{app.name} is uninstalled. No data was found.", parent=self.window)
        self.load()

    def remove_data(self, app: apps.WinApp, items) -> None:
        def done(stayed, error):
            if error:
                messagebox.showerror("Data was kept", str(error), parent=self.window)
            elif stayed:
                text = "\n".join(f"•  {item.label}: {why}" for item, why in stayed[:10])
                messagebox.showwarning("Some data was kept", text, parent=self.window)
            else:
                messagebox.showinfo("Done", f"Data of {app.name} is in the Recycle Bin.", parent=self.window)
            self.load()

        self.window.background(lambda: apps.remove_data(self.window.context(), app, items), done)


class DataDialog(tk.Toplevel):
    """What the uninstaller left behind, for the user to pick from."""

    def __init__(self, page: UninstallPage, app: apps.WinApp, items) -> None:
        super().__init__(page.window)
        self.page, self.app = page, app
        self.title(f"Data of {app.name}")
        self.transient(page.window)
        body = ttk.Frame(self, padding=int(18 * page.scale))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"{app.name} is uninstalled. It left this data:", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.choices = []
        for item in items:
            ticked = tk.BooleanVar(self, not item.blocked)
            text = f"{item.label}   {human(item.size)}" + (f"   ({item.blocked})" if item.blocked else "")
            box = ttk.Checkbutton(body, text=text, variable=ticked, command=self._count)
            box.state(["!alternate", "disabled" if item.blocked else "!disabled"])
            box.pack(anchor="w", pady=(int(8 * page.scale), 0))
            self.choices.append((item, ticked))
        ttk.Label(
            body, wraplength=int(460 * page.scale),
            text="It can hold saved logins, settings and your own work in this app. "
            "It moves to the Recycle Bin, so you can still restore it.",
        ).pack(anchor="w", pady=int(14 * page.scale))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        self.go = ttk.Button(buttons, command=self.accept)
        self.go.pack(side="right")
        keep = ttk.Button(buttons, text="Keep all", command=self.destroy)
        keep.pack(side="right", padx=int(8 * page.scale))
        keep.focus_set()
        self.bind("<Escape>", lambda _: self.destroy())
        self._count()
        self.geometry(f"+{page.window.winfo_rootx() + 60}+{page.window.winfo_rooty() + 60}")
        self.grab_set()

    def chosen(self):
        return [item for item, ticked in self.choices if ticked.get() and not item.blocked]

    def _count(self) -> None:
        items = self.chosen()
        self.go["text"] = f"Move {human(total_size(items))} to Recycle Bin" if items else "Move to Recycle Bin"
        self.go.state(["!disabled" if items else "disabled"])

    def accept(self) -> None:
        items = self.chosen()
        if self.page.window.busy:
            return  # the list behind is still loading; the button works again in a moment
        self.destroy()
        self.page.remove_data(self.app, items)

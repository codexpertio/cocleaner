"""The window. Plain Tk, so the program stays one small file."""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import __version__
from ..core import history
from ..core.cleaner import clean
from ..core.models import Method, Risk, total_size
from ..core.scanner import scan
from ..core.sizes import human
from .context import WinContext
from .rules import all_rules
from .uninstall import UninstallPage

TICK = {"all": "☑", "some": "◪", "none": "☐", "blocked": "–"}
RISK = {Risk.SAFE: "Safe", Risk.REVIEW: "Review first"}


def count(number: int) -> str:
    return f"{number} item" if number == 1 else f"{number} items"


def asset(name: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)  # set inside the packaged exe
    return Path(base) / name if base else Path(__file__).parents[2] / "packaging/windows" / name


class App(tk.Tk):
    def __init__(self, context=WinContext) -> None:
        super().__init__()
        self.context = context
        self.title("CoCleaner")
        self.results, self.picked, self.lines = [], {}, {}
        self.busy = False
        self.answers: queue.Queue = queue.Queue()
        scale = self.winfo_fpixels("1i") / 96
        self.geometry(f"{int(820 * scale)}x{int(600 * scale)}")
        self.minsize(int(520 * scale), int(380 * scale))
        try:
            self.iconbitmap(asset("cocleaner.ico"))
        except tk.TclError:
            pass

        pad = int(14 * scale)
        ttk.Style(self).configure("Treeview", rowheight=int(26 * scale))
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True)
        page = ttk.Frame(self.tabs)
        self.tabs.add(page, text="  Clean  ")
        top = ttk.Frame(page, padding=pad)
        top.pack(fill="x")
        self.heading = ttk.Label(top, font=("Segoe UI", 16, "bold"))
        self.heading.pack(anchor="w")
        self.detail = ttk.Label(top, wraplength=int(780 * scale))
        self.detail.pack(anchor="w")

        bottom = ttk.Frame(page, padding=pad)
        bottom.pack(side="bottom", fill="x")
        self.go = ttk.Button(bottom, text="Clean…", command=self.ask)
        self.go.pack(side="right")
        self.again = ttk.Button(bottom, text="Scan again", command=self.rescan)
        self.again.pack(side="right", padx=pad // 2)
        ttk.Button(bottom, text="History", command=self.show_history).pack(side="right")
        self.summary = ttk.Label(bottom)
        self.summary.pack(side="left")
        self.progress = ttk.Progressbar(self, mode="indeterminate")

        middle = ttk.Frame(page, padding=(pad, 0))
        middle.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(middle, columns=("size", "note"), selectmode="browse")
        for column, text, width, stretch in (
            ("#0", "What", 300, True), ("size", "Size", 90, False), ("note", "Good to know", 380, True)
        ):
            self.tree.heading(column, text=text, anchor="w")
            self.tree.column(column, width=int(width * scale), stretch=stretch, anchor="e" if column == "size" else "w")
        bar = ttk.Scrollbar(middle, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Button-1>", self._clicked)
        self.tree.bind("<space>", lambda _: self.toggle(self.tree.focus()))
        self.uninstall = UninstallPage(self, scale)
        self.tabs.add(self.uninstall, text="  Uninstall  ")
        self.tabs.bind("<<NotebookTabChanged>>", lambda _: self._open_tab())
        self.bind("<F5>", lambda _: self.uninstall.load() if self._on_uninstall() else self.rescan())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(50, self._listen)
        self.rescan()

    def _on_uninstall(self) -> bool:
        return self.tabs.index("current") == 1

    def _open_tab(self) -> None:
        if self._on_uninstall() and not self.uninstall.loaded:
            self.uninstall.load()

    # ------------------------------------------------------------ threads

    def background(self, work, done) -> None:
        self._set_busy(True)

        def run():
            try:
                self.answers.put((done, work(), None))
            except Exception as exc:  # noqa: BLE001 - shown to the user
                self.answers.put((done, None, exc))

        threading.Thread(target=run, daemon=True).start()

    def _listen(self) -> None:
        """Tk may only be used from its own thread, so results come through a queue."""
        try:
            while True:
                done, result, error = self.answers.get_nowait()
                self._set_busy(False)
                done(result, error)
                self._open_tab()  # the tab may have been opened while something else ran
        except queue.Empty:
            pass
        finally:
            self.after(50, self._listen)  # even after an error, or the window would freeze

    def report_callback_exception(self, _kind, error, _trace) -> None:
        """Tk prints errors to a console, which the packaged exe does not have."""
        messagebox.showerror("Something went wrong", f"{type(error).__name__}: {error}", parent=self)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.again.state(["disabled" if busy else "!disabled"])
        if busy:
            self.go.state(["disabled"])
            self.progress.pack(side="bottom", fill="x", before=self.tabs)
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.pack_forget()
            if self.results:
                self._draw()
        self.uninstall.refresh()

    # ------------------------------------------------------------ the list

    def rescan(self) -> None:
        if self.busy:
            return
        self.heading["text"] = "Looking for things to clean…"
        self.detail["text"] = "Nothing is changed."
        self.background(lambda: scan(self.context(), all_rules()), self._scanned)

    def _scanned(self, results, error) -> None:
        if error:
            self.heading["text"] = "The scan failed"
            self.detail["text"] = str(error)
            return
        self.results = [r for r in results if r.items or r.error]
        self.picked = {
            r.rule.id: {i.key for i in r.items if not i.blocked} if r.rule.risk is Risk.SAFE else set()
            for r in self.results
        }
        self.tree.delete(*self.tree.get_children())
        self.lines = {}
        for number, result in enumerate(self.results):
            rule, parent = result.rule, f"r{number}"
            note = result.error or f"{RISK[rule.risk]}. {rule.effect}"
            size = "" if result.error else human(total_size(result.items))
            self.tree.insert("", "end", parent, text=rule.title, values=(size, note))
            self.lines[parent] = (result, None)
            for index, item in enumerate(result.items):
                child = f"{parent}i{index}"
                self.tree.insert(parent, "end", child, values=(human(item.size), item.blocked or item.note))
                self.lines[child] = (result, item)
        safe = [i for r in self.results if r.rule.risk is Risk.SAFE for i in r.items if not i.blocked]
        rest = [i for r in self.results if r.rule.risk is Risk.REVIEW for i in r.items]
        if safe:
            self.heading["text"] = f"{human(total_size(safe))} safe to clean"
        else:
            self.heading["text"] = f"{human(total_size(rest))} to review" if rest else "Nothing to clean"
        self.detail["text"] = "Click a box to select it. Open a row to see what is in it."
        self._draw()

    def _draw(self) -> None:
        for line, (result, item) in self.lines.items():
            picked = self.picked[result.rule.id]
            free = [i for i in result.items if not i.blocked]
            if item:
                state = "blocked" if item.blocked else "all" if item.key in picked else "none"
                text = item.label
            else:
                text = result.rule.title
                state = "blocked" if not free else "none" if not picked else "all" if len(picked) == len(free) else "some"
            self.tree.item(line, text=f"{TICK[state]}  {text}")
        items = [i for _, found in self.selected() for i in found]
        self.summary["text"] = f"{count(len(items))} selected, {human(total_size(items))}" if items else "Nothing selected"
        self.go.state(["!disabled" if items and not self.busy else "disabled"])

    def _clicked(self, event) -> None:
        # The arrow opens a row; anywhere else on the name ticks it.
        if self.tree.identify_column(event.x) == "#0" and "indicator" not in self.tree.identify_element(event.x, event.y):
            self.toggle(self.tree.identify_row(event.y))

    def toggle(self, line: str) -> None:
        if self.busy or line not in self.lines:
            return
        result, item = self.lines[line]
        picked = self.picked[result.rule.id]
        if item:
            if not item.blocked:
                picked ^= {item.key}
        else:
            free = {i.key for i in result.items if not i.blocked}
            everything = picked == free
            picked.clear()
            if not everything:
                picked |= free
        self._draw()

    def selected(self):
        pairs = [(r.rule, [i for i in r.items if i.key in self.picked[r.rule.id]]) for r in self.results]
        return [(rule, items) for rule, items in pairs if items]

    # ------------------------------------------------------------ cleaning

    def ask(self) -> None:
        chosen = self.selected()
        if not chosen or self.busy:
            return
        trash = [i for rule, items in chosen if rule.method is Method.TRASH for i in items]
        delete = [i for rule, items in chosen if rule.method is not Method.TRASH for i in items]
        lines = []
        if delete:
            lines.append(f"{count(len(delete))} ({human(total_size(delete))}) will be deleted permanently.")
        if trash:
            lines.append(f"{count(len(trash))} ({human(total_size(trash))}) will go to the Recycle Bin.")
        lines.append("Includes: " + ", ".join(rule.title for rule, _ in chosen) + ".")
        if messagebox.askokcancel("Clean these?", "\n\n".join(lines), icon="warning", default="cancel", parent=self):
            self.clean(chosen)

    def clean(self, chosen) -> None:
        wanted = {rule.id: {i.key for i in items} for rule, items in chosen}

        def work():
            ctx = self.context()  # a fresh look: things may have changed since the scan
            fresh = scan(ctx, [rule for rule, _ in chosen])
            return clean(ctx, [(r.rule, [i for i in r.items if i.key in wanted[r.rule.id]]) for r in fresh])

        self.heading["text"] = "Cleaning…"
        self.detail["text"] = ""
        self.background(work, self._cleaned)

    def _cleaned(self, report, error) -> None:
        if error:
            messagebox.showerror("Cleaning stopped", str(error), parent=self)
        else:
            lines = [f"Freed {human(report.freed)}."]
            if report.trashed:
                lines.append(f"{human(report.trashed)} moved to the Recycle Bin. Empty it to free the space.")
            if report.skipped:
                lines.append(f"Left alone: {count(len(report.skipped))}.")
                lines += [f"•  {item.label}: {why}" for _, item, why in report.skipped[:10]]
            messagebox.showinfo("Done", "\n".join(lines), parent=self)
        self.rescan()

    def show_history(self) -> None:
        window = tk.Toplevel(self)
        window.title("History")
        text = tk.Text(window, wrap="none", width=90, height=24, padx=10, pady=10)
        for entry in reversed(history.read(self.context())):
            text.insert("end", f"{entry.get('time')}   {entry.get('title')}   {human(entry.get('bytes'))}\n")
            for path in entry.get("paths", [])[:50]:
                text.insert("end", f"        {path}\n")
        if text.compare("end-1c", "==", "1.0"):
            text.insert("end", "Nothing cleaned yet.")
        text.configure(state="disabled")
        text.pack(fill="both", expand=True)

    def _close(self) -> None:
        if self.busy and not messagebox.askokcancel("Still working", "Close anyway?", default="cancel", parent=self):
            return
        self.destroy()


def main() -> int:
    if "--version" in sys.argv:
        print(__version__)
        return 0
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled screens
    except (AttributeError, OSError):
        pass
    App().mainloop()
    return 0

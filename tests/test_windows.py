"""Windows rules on a fake home. Also runs on Linux, apart from the marked tests."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from cocleaner.core import history
from cocleaner.core.cleaner import clean
from cocleaner.core.safety import UnsafePath
from cocleaner.core.scanner import scan
from cocleaner.core.settings import Settings
from cocleaner.core.sizes import extended, measure
from cocleaner.windows import apps, remove
from cocleaner.windows.context import WinContext
from cocleaner.windows.rules import BrowserCache, CrashDumps, DeveloperCaches, Installers, TempFiles, Unfinished

ON_WINDOWS = os.name == "nt"


class FakeHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))
        self.running = ""
        self.ctx = self.context()

    def context(self):
        return WinContext(self.home, lambda: self.running, Settings())

    def write(self, path, size=5000, old=False):
        full = self.home / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b"x" * size)
        if old:
            os.utime(full, (0, 0))
            os.utime(full.parent, (0, 0))
        return full

    def clean(self, *rules):
        results = scan(self.ctx, list(rules))
        self.assertEqual([r.error for r in results if r.error], [])
        return clean(self.ctx, [(r.rule, r.items) for r in results])


class Rules(FakeHome):
    def test_browser_cache_keeps_logins(self):
        profile = "AppData/Local/Google/Chrome/User Data/Default"
        cache = self.write(f"{profile}/Cache/Cache_Data/f_1")
        kept = [self.write(f"{profile}/{n}") for n in ("Network/Cookies", "Login Data", "History", "Bookmarks")]
        self.clean(BrowserCache())
        self.assertFalse(cache.exists())
        self.assertTrue(all(k.exists() for k in kept))
        self.assertEqual(history.read(self.ctx)[0]["rule"], "browser-cache")

    def test_running_browser_is_left_alone(self):
        cache = self.write("AppData/Local/Microsoft/Edge/User Data/Default/Cache/f")
        self.running = '"msedge.exe","1234","Console","1","100,000 K"\n'
        report = self.clean(BrowserCache())
        self.assertTrue(cache.exists())
        self.assertIn("close Microsoft Edge", report.skipped[0][2])

    def test_unknown_processes_stop_the_browser_rule(self):
        self.write("AppData/Local/Microsoft/Edge/User Data/Default/Cache/f")

        def fail():
            raise OSError("no tasklist")

        result = scan(WinContext(self.home, fail, Settings()), [BrowserCache()])[0]
        self.assertTrue(result.error)
        self.assertEqual(result.items, [])

    @unittest.skipIf(ON_WINDOWS, "files made just now have a new creation time")
    def test_only_old_temp_files(self):
        old = self.write("AppData/Local/Temp/old.tmp", old=True)
        new = self.write("AppData/Local/Temp/new.tmp")
        self.clean(TempFiles())
        self.assertEqual((old.exists(), new.exists()), (False, True))

    def test_new_temp_files_stay(self):
        new = self.write("AppData/Local/Temp/app/new.tmp")
        self.clean(TempFiles())
        self.assertTrue(new.exists())

    def test_dev_caches_and_dumps(self):
        gone = [self.write("AppData/Local/pip/Cache/a/b"), self.write("AppData/Local/CrashDumps/x.dmp")]
        self.clean(DeveloperCaches(), CrashDumps())
        self.assertFalse(any(g.exists() for g in gone))

    def test_interrupted_cleaning_is_found_again(self):
        half = self.write("AppData/Local/Google/Chrome/User Data/Default/Cache.0a1b2c3d.cocleaner/f")
        mine = self.write("AppData/Local/Temp/notes.cocleaner")
        self.clean(Unfinished())
        self.assertEqual((half.parent.exists(), mine.exists()), (False, True))

    def test_installers_are_recognised(self):
        for name in ("Tool-Setup.exe", "thing.msi", "portable.exe", "report.pdf"):
            self.write(f"Downloads/{name}")
        self.assertEqual({i.key for i in Installers().scan(self.ctx)}, {"Tool-Setup.exe", "thing.msi"})
        with mock.patch.object(remove, "recycle") as recycle:
            self.clean(Installers())
        self.assertEqual(recycle.call_count, 2)


class Safety(FakeHome):
    def test_protected_places(self):
        for path in ("", "AppData", "AppData/Local", "AppData/Local/Temp", "Downloads", "Documents/a", ".ssh/id"):
            with self.assertRaises(UnsafePath, msg=path):
                remove.check(self.home / path, self.ctx, [self.home.parent])
        with self.assertRaises(UnsafePath):
            remove.check(self.home / "AppData/Local/x", self.ctx, [self.home / "AppData/Local/Temp"])

    def test_never_touch_list(self):
        cache = self.write("AppData/Local/pip/Cache/f")
        self.ctx.settings = Settings(exclude=[str(cache.parent)])
        self.clean(DeveloperCaches())
        self.assertTrue(cache.exists())


class Apps(FakeHome):
    def app(self, key, **values):
        return apps.parse((0, 0, key), {"UninstallString": r"C:\x\u.exe", **values})

    def found(self, app, *others):
        items = apps.find_data(self.ctx, app, [app, *others])
        return {i.label.replace("\\", "/"): i.blocked for i in items}

    def test_hidden_entries(self):
        self.assertIsNone(self.app("a"))
        self.assertIsNone(self.app("a", DisplayName="Part", SystemComponent=1))
        self.assertIsNone(self.app("a", DisplayName="Update", ParentKeyName="Office"))
        self.assertTrue(self.app("a", DisplayName="Fixed", NoRemove=1).blocked)
        self.assertTrue(apps.parse((0, 0, "a"), {"DisplayName": "No uninstaller"}).blocked)

    def test_names(self):
        for name in ("Cool App 1.2.3", "Cool App 1.2.3 (x64)", "Cool App (User)", "Cool App version 2.0", "Cool App 22.1 (x64 en-US)"):
            self.assertEqual(apps.base_name(name), "Cool App", name)
        self.assertEqual(apps.base_name("Notepad++ (64-bit x64)"), "Notepad++ (64-bit x64)")

    def test_commands(self):
        guid = "{01234567-89ab-cdef-0123-456789abcdef}"
        msi = self.app(guid, DisplayName="Msi", WindowsInstaller=1, UninstallString=f"MsiExec.exe /I{guid}")
        program, arguments = apps.split_command(msi.command, lambda _: True)
        self.assertTrue(program.lower().endswith(r"system32\msiexec.exe"))
        self.assertEqual(arguments, f"/x{guid}")
        path = r"C:\Program Files\Cool App\unins000.exe"
        for command in (f'"{path}" /a "b c"', f'{path} /a "b c"'):
            self.assertEqual(apps.split_command(command, lambda p: p == path), (path, '/a "b c"'))
        for bad in ("evil.exe /x", r"C:\gone.exe"):
            with self.assertRaises(apps.UninstallError):
                apps.split_command(bad, lambda _: False)

    def test_data_by_name_and_publisher(self):
        for path in (
            "Roaming/Cool App", "Local/CoolCorp/Cool App", "Local/CoolCorp/Other", "Local/Cool App Two",
            "Roaming/Microsoft/Cool App", "Local/Else/Cool App",
        ):
            self.write(f"AppData/{path}/f")
        app = self.app("x", DisplayName="Cool App 1.0.2", Publisher="CoolCorp")
        self.assertEqual(self.found(app), {"AppData/Roaming/Cool App": "", "AppData/Local/CoolCorp/Cool App": ""})

    def test_chrome_data(self):
        self.write("AppData/Local/Google/Chrome/User Data/f")
        self.write("AppData/Local/Google/DriveFS/f")
        app = self.app("Google Chrome", DisplayName="Google Chrome", Publisher="Google LLC")
        self.assertEqual(self.found(app), {"AppData/Local/Google/Chrome": ""})

    def test_vague_names_match_nothing(self):
        for folder in ("Local/Google", "Local/Programs", "Roaming/Microsoft", "Local/Temp", "Local/Packages", "Local/app"):
            self.write(f"AppData/{folder}/x/f")
        for name in ("Google", "Programs", "Microsoft", "Temp", "Packages", "App", "日本語"):
            self.assertEqual(self.found(self.app("k", DisplayName=name, Publisher=name)), {}, name)

    def test_data_shared_with_another_app_is_blocked(self):
        self.write("AppData/Roaming/Cool/f")
        self.write("AppData/Local/Programs/Cool/Cool2/f")
        old = self.app("a", DisplayName="Cool 1.0")
        new = self.app("b", DisplayName="Cool 2.0")
        self.assertTrue(all("Cool 2.0" in why for why in self.found(old, new).values()))
        inside = self.app("c", DisplayName="Else", InstallLocation=str(self.home / "AppData/Local/Programs/Cool/Cool2"))
        self.assertIn("Else", self.found(old, inside)["AppData/Local/Programs/Cool"])

    def test_data_stays_while_the_app_is_installed(self):
        kept = self.write("AppData/Roaming/Cool/f")
        app = self.app("a", DisplayName="Cool")
        items = apps.find_data(self.ctx, app, [app])
        with mock.patch.object(apps, "is_installed", lambda _: True), self.assertRaises(apps.UninstallError):
            apps.remove_data(self.ctx, app, items)
        self.assertTrue(kept.exists())

    def test_only_picked_data_is_recycled(self):
        self.write("AppData/Roaming/Cool/f")
        self.write("AppData/Local/Cool/f")
        app = self.app("a", DisplayName="Cool")
        items = apps.find_data(self.ctx, app, [app])
        with mock.patch.object(apps, "is_installed", lambda _: False), mock.patch.object(apps, "installed", list), \
             mock.patch.object(remove, "recycle") as recycle:
            self.assertEqual(apps.remove_data(self.ctx, app, items[:1]), [])
        recycle.assert_called_once_with(items[0].paths[0])
        self.assertEqual(history.read(self.ctx)[0]["title"], "Data of Cool")


@unittest.skipUnless(ON_WINDOWS, "needs real Windows behaviour")
class RealWindows(FakeHome):
    def test_sizes(self):
        for n in range(3):
            self.write(f"many/{n}", 100_000)
        self.assertGreaterEqual(measure(self.home / "many").reclaimable, 300_000)

    def test_open_file_keeps_the_folder_whole(self):
        busy, other = self.write("AppData/Local/pip/Cache/busy"), self.write("AppData/Local/pip/Cache/other")
        with busy.open("rb"):
            report = self.clean(DeveloperCaches())
        self.assertIn("in use by", report.skipped[0][2])
        self.assertTrue(busy.exists() and other.exists())

    def test_half_deleted_folder_gets_its_name_back(self):
        kept = self.write("AppData/Local/pip/Cache/kept")
        with mock.patch.object(remove.shutil, "rmtree", side_effect=PermissionError):
            report = self.clean(DeveloperCaches())
        self.assertIn("partly", report.skipped[0][2])
        self.assertTrue(kept.exists())

    def test_read_only_file_is_deleted(self):
        file = self.write("AppData/Local/pip/Cache/locked")
        os.chmod(file, 0o444)
        self.assertEqual(self.clean(DeveloperCaches()).skipped, [])
        self.assertEqual(list((self.home / "AppData/Local/pip").iterdir()), [])

    def test_very_long_paths(self):
        cache = self.home / "AppData/Local/pip/Cache"
        deep = extended(str(cache / Path(*["d" * 60] * 6)))
        os.makedirs(deep)
        with open(os.path.join(deep, "file"), "wb") as out:
            out.write(b"x" * 100_000)
        self.assertGreaterEqual(measure(cache).reclaimable, 100_000)
        self.assertEqual(self.clean(DeveloperCaches()).skipped, [])
        self.assertFalse(cache.exists())

    def test_junction_target_survives(self):
        keep = self.write("Documents/keep")
        self.write("AppData/Local/pip/Cache/f")
        link = self.home / "AppData/Local/pip/Cache/docs"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(keep.parent)], check=True, capture_output=True)
        self.clean(DeveloperCaches())
        self.assertFalse(link.exists())
        self.assertTrue(keep.exists())

    def test_recycle(self):
        file = self.write("Downloads/Tool-Setup.exe")
        remove.recycle(file)
        self.assertFalse(file.exists())

    def test_window_uninstalls_an_app_and_its_data(self):
        """A made-up app, its real registry entry and a real uninstaller, through the window."""
        import winreg

        from cocleaner.windows import app as window, uninstall

        key = apps.UNINSTALL + r"\CoCleanerTestApp"
        data = self.write("AppData/Roaming/CoCleanerTestApp/settings")
        script = self.write("uninstaller/remove me.py")
        script.write_text(f"import time, winreg\ntime.sleep(1)\nwinreg.DeleteKey(winreg.HKEY_CURRENT_USER, {key!r})\n")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as entry:
            winreg.SetValueEx(entry, "DisplayName", 0, winreg.REG_SZ, "CoCleanerTestApp 1.0")
            winreg.SetValueEx(entry, "UninstallString", 0, winreg.REG_SZ, f'"{sys.executable}" "{script}"')

        def forget():
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except FileNotFoundError:
                pass

        self.addCleanup(forget)
        shown = []
        boxes = mock.patch.multiple(
            uninstall.messagebox, askokcancel=lambda *a, **k: True,
            **{n: lambda title, text, **k: shown.append((title, text)) for n in ("showinfo", "showerror", "showwarning")},
        )
        with boxes:
            main = window.App(self.context)
            self.addCleanup(main.destroy)

            def wait(ready):
                end = time.time() + 40
                while not ready():
                    self.assertLess(time.time(), end, f"too slow: {shown}")
                    main.update()
                    time.sleep(0.02)

            page = main.uninstall
            main.tabs.select(1)
            wait(lambda: page.loaded and not main.busy)
            page.query.set("CoCleanerTestApp")
            line = page.tree.get_children()
            self.assertEqual(len(line), 1)
            page.tree.selection_set(line)
            wait(lambda: page.go.instate(["!disabled"]))
            page.go.invoke()
            dialogs = lambda: [w for w in main.winfo_children() if isinstance(w, uninstall.DataDialog)]
            wait(lambda: dialogs() and not main.busy)
            self.assertTrue(data.exists())
            dialogs()[0].go.invoke()
            wait(lambda: shown)
            wait(lambda: not main.busy)
        self.assertEqual(shown, [("Done", "Data of CoCleanerTestApp 1.0 is in the Recycle Bin.")])
        self.assertFalse(data.exists())

    def test_process_list(self):
        self.assertTrue(any("python" in n for n in WinContext(self.home).process_names))


if __name__ == "__main__":
    unittest.main()

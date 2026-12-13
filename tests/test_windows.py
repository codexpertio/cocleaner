"""Windows rules on a fake home. Also runs on Linux, apart from the marked tests."""

import json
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
from cocleaner.windows import apps, helper, memory, native, remove
from cocleaner.windows.context import WinContext
from cocleaner.windows.rules import (
    AppCaches, BrokenShortcuts, BrowserCache, CrashDumps, DeveloperCaches, Installers, OrphanedData,
    SystemCrashes, TempFiles, Unfinished, WindowsLogs, WindowsUpdate, all_rules, shortcut_target,
)

ON_WINDOWS = os.name == "nt"


class FakeHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))
        self.running = ""
        self.ctx = self.context()

    def context(self):
        return WinContext(self.home, lambda: self.running, Settings(), self.home / "Windows")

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
        items, _ = apps.find_data(self.ctx, app, [app, *others])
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

    def test_only_picked_data_goes_after_the_app(self):
        kept = self.write("AppData/Local/Cool/f")
        self.write("AppData/Roaming/Cool/f")
        app = apps.leftovers_of(self.app("a", DisplayName="Cool"))
        data = [i for i in apps.find_data(self.ctx, app, [app])[0] if "Roaming" in i.key]
        with mock.patch.object(apps, "installed", list), mock.patch.object(remove, "recycle") as recycle:
            report = apps.uninstall(self.ctx, app, apps.Plan(), data, False)
        recycle.assert_called_once_with(data[0].paths[0])
        self.assertEqual(len(report.done), 1)
        self.assertTrue(kept.exists())
        self.assertEqual(history.read(self.ctx)[0]["title"], "Data of Cool")

    def test_store_names_are_checked(self):
        app = apps.WinApp(("store", "x", "x'; Remove-Item C:"), "X", source="store")
        with mock.patch.object(native, "powershell") as shell, self.assertRaises(apps.UninstallError):
            apps.uninstall(self.ctx, app, apps.Plan(), [], False)
        shell.assert_not_called()
        self.assertTrue(apps.PACKAGE.fullmatch("SpotifyAB.SpotifyMusic_1.2.3.0_x64__zpdnekdrzrea0"))


class Admin(FakeHome):
    def test_system_rules_find_their_files(self):
        old = [self.write("Windows/Logs/CBS/CbsPersist_2026.cab"), self.write("Windows/Minidump/a.dmp")]
        self.write("Windows/Logs/CBS/CBS.log")
        found = [i.paths[0] for rule in (WindowsLogs(), SystemCrashes()) for i in rule.scan(self.ctx)]
        self.assertEqual(found, old)
        self.write("Windows/SoftwareDistribution/Download/new")
        self.assertEqual(WindowsUpdate().scan(self.ctx), [])

    def test_system_rules_never_run_in_the_window(self):
        file = self.write("Windows/Minidump/a.dmp")
        report = self.clean(SystemCrashes())
        self.assertTrue(file.exists())
        self.assertEqual(report.skipped[0][2], "needs root")

    def serve(self, request, replies=()):
        """Run the helper on a fake pipe."""
        sent = []

        class Pipe:
            waiting = [request if isinstance(request, bytes) else json.dumps(request).encode(), *replies]

            def recv_bytes(self, _=None):
                return self.waiting.pop(0)

            def poll(self, _=0):
                return bool(self.waiting)

            def send_bytes(self, data):
                sent.append(json.loads(data))

        with mock.patch.object(helper, "WinContext", lambda settings: self.ctx):
            return helper.serve(Pipe()), sent

    def test_helper_acts_only_on_its_own_findings(self):
        dump, other = self.write("Windows/Minidump/a.dmp"), self.write("Windows/System32/important")
        with mock.patch.object(native, "trusted_owner", lambda _: True, create=True):
            code, sent = self.serve({"actions": [{"type": "clean", "rule": "crash-reports", "keys": [str(dump), str(other)]}]})
        self.assertEqual((code, dump.exists(), other.exists()), (0, False, True))
        self.assertEqual([e["error"] for e in sent if "key" in e], ["", "no longer there, or in use"])

    def test_helper_refuses_anything_else(self):
        for action in (
            {"type": "clean", "rule": "temp-files", "keys": ["x"]}, {"type": "clean", "rule": "crash-reports", "keys": "x"},
            {"type": "run", "command": "x"}, "x",
        ):
            self.assertEqual(self.serve({"actions": [action]})[0], 2, action)
        self.assertEqual(self.serve(b"nonsense")[0], 2)

    def test_helper_stops_when_cancelled(self):
        files = [self.write(f"Windows/Minidump/{n}.dmp") for n in "ab"]
        action = {"type": "clean", "rule": "crash-reports", "keys": [str(f) for f in files]}
        _, sent = self.serve({"actions": [action]}, [b"cancel"])
        self.assertTrue(all(f.exists() for f in files))
        self.assertEqual({e["error"] for e in sent if "key" in e}, {"cancelled"})

    def test_app_caches(self):
        self.write("AppData/Roaming/Chatty/Code Cache/a")
        self.write("AppData/Roaming/Plain/Cache/a")
        state = self.write("AppData/Roaming/Chatty/Local State")
        self.assertEqual([i.label for i in AppCaches().scan(self.ctx)], ["Chatty"])
        self.clean(AppCaches())
        self.assertTrue(state.exists())
        self.assertFalse((state.parent / "Code Cache").exists())

    def test_rule_ids_are_unique(self):
        ids = [r.id for r in all_rules()]
        self.assertEqual(len(ids), len(set(ids)))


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

    def fake_app(self):
        """A made-up app with a real registry entry and a real uninstaller."""
        import winreg

        key = apps.UNINSTALL + r"\CoCleanerTestApp"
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
        return next(a for a in apps.installed() if a.name == "CoCleanerTestApp 1.0")

    def test_uninstall_removes_app_then_data(self):
        picked = self.write("AppData/Roaming/CoCleanerTestApp/settings")
        kept = self.write("AppData/Local/CoCleanerTestApp/other")
        app = self.fake_app()
        data = [i for i in apps.find_data(self.ctx, app, apps.installed())[0] if "Roaming" in i.key]
        report = apps.uninstall(self.ctx, app, apps.make_plan(self.ctx, app), data, False)
        self.assertEqual(report.skipped, [])
        self.assertFalse(apps.is_installed(app))
        self.assertEqual((picked.exists(), kept.exists()), (False, True))
        self.assertIn(("CoCleanerTestApp 1.0", ""), apps.removed(self.ctx))
        left = OrphanedData().scan(self.ctx)
        self.assertEqual([i.paths[0] for i in left], [kept.parent])

    def test_stop_waiting_keeps_the_data(self):
        picked = self.write("AppData/Roaming/CoCleanerTestApp/settings")
        app = self.fake_app()
        data, _ = apps.find_data(self.ctx, app, [app])
        self.ctx.cancelled = lambda: True
        with self.assertRaises(helper.Cancelled):
            apps.uninstall(self.ctx, app, apps.make_plan(self.ctx, app), data, False)
        self.assertTrue(picked.exists())
        time.sleep(3)  # let the fake uninstaller finish before its script goes

    def test_memory(self):
        now = memory.totals(self.ctx)
        self.assertGreater(now["total"], now["available"])
        self.assertGreaterEqual(now["swap_total"], now["swap_free"])
        me = next(p for p in memory.processes(self.ctx) if p.pid == os.getpid())
        self.assertEqual(os.path.normcase(me.exe), os.path.normcase(os.path.realpath(sys.executable)))
        self.assertGreater(me.memory, 1_000_000)

    def test_closing_a_program(self):
        code = "import ctypes; ctypes.windll.user32.MessageBoxW(None, 'x', 'cocleaner test', 0)"
        for force in (False, True):
            child = subprocess.Popen([sys.executable, "-c", code])
            self.addCleanup(child.kill)
            mine = []
            end = time.time() + 20
            while not any(p.window for p in mine) and time.time() < end:
                mine = [p for p in memory.processes(self.ctx) if p.pid == child.pid]
            self.assertTrue(memory.group(mine, 0)[0].closable)
            self.assertEqual(memory.close(self.ctx, mine, force), [])
            child.wait(5)

    def test_icons_and_names(self):
        notepad = str(native.windows_folder() / "System32/notepad.exe")
        self.assertEqual(len(native.icon_pixels(notepad + ",0", 64)), 64 * 64 * 4)
        self.assertIsNone(native.icon_pixels(r"C:\missing.exe", 64))
        self.assertIn("otepad", native.description(notepad))

    def test_powershell_values_are_not_code(self):
        nasty = "a'; Write-Output b; $(1+1) \u00e9"
        self.assertEqual(native.powershell("$env:CC_X", x=nasty).strip(), nasty)
        with self.assertRaises(Exception):
            native.powershell("throw 'no'")

    def test_store_apps_can_be_listed(self):
        for app in apps.store_apps():
            self.assertTrue(apps.PACKAGE.fullmatch(app.ident), app.ident)

    def test_shortcuts(self):
        menu = self.home / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs"
        menu.mkdir(parents=True)
        there, gone = self.write("program \u00e9.exe"), self.write("gone \u00e9.exe")
        for name, target in (("good", there), ("bad", gone)):
            native.powershell(
                "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CC_LINK); $s.TargetPath = $env:CC_TARGET; $s.Save()",
                link=str(menu / f"{name}.lnk"), target=str(target),
            )
        self.assertEqual(shortcut_target((menu / "good.lnk").read_bytes()).lower(), str(there).lower())
        gone.unlink()
        self.assertEqual([i.label for i in BrokenShortcuts().scan(self.ctx)], ["bad"])
        self.clean(BrokenShortcuts())
        self.assertEqual([p.name for p in menu.iterdir()], ["good.lnk"])

    @unittest.skipUnless(os.environ.get("CI"), "deletes as administrator")
    def test_admin_delete_stays_out_of_user_folders(self):
        keep = self.write("Documents/keep")
        mine = self.write("root/mine/a")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(mine.parent / "link"), str(keep.parent)], check=True, capture_output=True)
        with mock.patch.object(native, "trusted_owner", lambda path: not path.endswith("mine")), self.assertRaises(OSError):
            remove.delete_as_admin(mine.parent.parent)
        self.assertTrue(mine.exists())
        with mock.patch.object(native, "trusted_owner", lambda path: True):
            remove.delete_as_admin(mine.parent.parent)
        self.assertFalse(mine.parent.parent.exists())
        self.assertTrue(keep.exists())
        self.assertTrue(native.trusted_owner(str(native.windows_folder() / "Temp")))

    def test_process_list(self):
        self.assertTrue(any("python" in n for n in WinContext(self.home).process_names))


if __name__ == "__main__":
    unittest.main()

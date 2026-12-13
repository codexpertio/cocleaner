"""Windows rules on a fake home. Also runs on Linux, apart from the marked tests."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cocleaner.core import history
from cocleaner.core.cleaner import clean
from cocleaner.core.safety import UnsafePath
from cocleaner.core.scanner import scan
from cocleaner.core.settings import Settings
from cocleaner.core.sizes import extended, measure
from cocleaner.windows import remove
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

    def test_process_list(self):
        self.assertTrue(any("python" in n for n in WinContext(self.home).process_names))


if __name__ == "__main__":
    unittest.main()

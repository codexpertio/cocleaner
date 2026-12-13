"""Everything runs inside a temporary fake root and home. Nothing real is touched."""

import hashlib
import io
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

if sys.platform == "win32":
    raise unittest.SkipTest("Ubuntu only")

from cocleaner import memory
from cocleaner.apps import App, find_data, list_apps, make_plan, remove_package, uninstall
from cocleaner.cli.main import main, printable
from cocleaner.core import compat, history, update
from cocleaner.core.cleaner import clean
from cocleaner.core.context import ActionError, Context
from cocleaner.core.safety import UnsafePath, check_removable
from cocleaner.core.scanner import scan
from cocleaner.core.settings import Settings
from cocleaner.core.sizes import measure
from cocleaner.helper import main as helper_main
from cocleaner.leftovers import (
    BrokenLaunchers,
    BrokenServices,
    InstallerFiles,
    OldKernelFolders,
    OptFolders,
    OrphanedData,
    PackageLeftovers,
    SnapLeftovers,
    UnusedSources,
    exec_program,
)
from cocleaner.rules.system import JournalLogs, OldSnaps, TempFiles, UnusedPackages
from cocleaner.rules.user import AppCaches, BrowserCache, Thumbnails, Trash

OUTPUT = {
    "dpkg-query": "ii \tlinux-image-7.0\t10\nrc \tlinux-modules-6.0\t\nrc \tcups\t5\nii \toldlib\t100\n",
    "apt-get": "Reading package lists...\nRemv oldlib [1.0]\n",
    "journalctl": "Archived and active journals take up 1.0G in the file system.\n",
    "snap list": "Name Version Rev Tracking Publisher Notes\nfirefox 1 9 stable m -\n",
    "snap list --all": (
        "Name Version Rev Tracking Publisher Notes\n"
        "firefox 1 8 stable m disabled\nfirefox 2 9 stable m -\n"
    ),
}


def fake_run(args):
    if args[0] == "snap":
        return OUTPUT[" ".join(args)]
    return OUTPUT.get(args[0])


class FakeSystem(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.home = self.root / "home/tester"
        self.home.mkdir(parents=True)
        self.ctx = self.context()
        # The real helper would clean this computer, not the fake one.
        guard = mock.patch("cocleaner.helper._command", side_effect=AssertionError("real helper called"))
        guard.start()
        self.addCleanup(guard.stop)

    def context(self):
        return Context(self.home, self.root, fake_run, kernel="7.0", search_path="")

    def write(self, path, data=b"x" * 5000):
        full = path if isinstance(path, Path) else self.home / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data.encode() if isinstance(data, str) else data)
        return full

    def process(self, pid, name, opened=None):
        folder = self.root / "proc" / str(pid)
        (folder / "fd").mkdir(parents=True)
        (folder / "comm").write_text(name + "\n")
        if opened:
            (folder / "fd/3").symlink_to(opened)

    def run_clean(self, *rules):
        results = scan(self.ctx, list(rules))
        self.assertEqual([r.error for r in results if r.error], [])
        return clean(self.ctx, [(r.rule, r.items) for r in results])


class Sizes(FakeSystem):
    def test_hard_link_counts_only_when_every_link_goes(self):
        first = self.write("a/file", b"x" * 100_000)
        (self.home / "b").mkdir()
        os.link(first, self.home / "b/link")
        self.assertLess(measure(self.home / "a").reclaimable, 100_000)
        together = measure(self.home / "a")
        together.merge(measure(self.home / "b"))
        self.assertGreaterEqual(together.reclaimable, 100_000)

    def test_symlink_target_is_not_counted(self):
        big = self.write("Documents/big", b"x" * 100_000)
        (self.home / "cache").mkdir()
        (self.home / "cache/link").symlink_to(big.parent)
        self.assertLess(measure(self.home / "cache").reclaimable, 100_000)


class Safety(FakeSystem):
    def refused(self, path, allowed):
        with self.assertRaises(UnsafePath):
            check_removable(path, self.ctx, allowed)

    def test_protected_folders(self):
        everything = [self.root]
        for path in (self.home, self.home / ".cache", self.root / "etc", self.root / "home"):
            self.refused(path, everything)
        for path in ("Documents/a", ".ssh/id", ".local/share/keyrings/k"):
            self.refused(self.home / path, everything)
        self.refused(self.root / "usr/bin/x", everything)

    def test_outside_rule_folder_and_dot_dot(self):
        cache = self.home / ".cache"
        self.refused(self.home / "other", [cache])
        self.refused(cache, [cache])
        self.refused(cache / ".." / "other", [cache])

    def test_symlinked_parent(self):
        self.write("projects/keep")
        (self.home / ".cache").symlink_to(self.home / "projects")
        self.refused(self.home / ".cache/keep", [self.home / ".cache"])

    def test_mount_point(self):
        target = self.home / ".cache/app"
        self.write(target / "f")
        self.write(self.root / "proc/self/mountinfo", f"1 2 0:1 / {target}/disk rw - ext4 d rw\n")
        self.refused(target, [self.home / ".cache"])


class OldPythonDelete(unittest.TestCase):
    """The delete used before Python 3.11, checked on every version."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        (self.base / "keep").mkdir()
        (self.base / "keep/file").write_text("x")
        self.folder = os.open(self.base, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.folder)

    def test_deletes_tree_but_never_follows_links(self):
        (self.base / "gone/deep/deeper").mkdir(parents=True)
        (self.base / "gone/deep/file").write_text("x")
        (self.base / "gone/deep/folder-link").symlink_to(self.base / "keep")
        (self.base / "gone/file-link").symlink_to(self.base / "keep/file")
        compat._rmtree_at("gone", self.folder)
        self.assertFalse((self.base / "gone").exists())
        self.assertTrue((self.base / "keep/file").exists())

    def test_refuses_a_link_in_place_of_the_folder(self):
        (self.base / "link").symlink_to(self.base / "keep")
        with self.assertRaises(OSError):
            compat._rmtree_at("link", self.folder)
        self.assertTrue((self.base / "keep/file").exists())


class UserCleaning(FakeSystem):
    def test_delete_removes_link_not_target(self):
        keep = self.write("Documents/keep")
        self.write(".cache/thumbnails/large/a.png")
        (self.home / ".cache/thumbnails/docs").symlink_to(keep.parent)
        report = self.run_clean(Thumbnails())
        self.assertEqual(len(report.done), 2)
        self.assertEqual(list((self.home / ".cache/thumbnails").iterdir()), [])
        self.assertTrue(keep.exists())
        self.assertEqual(history.read(self.ctx)[0]["rule"], "thumbnails")

    def test_symlinked_rule_folder_is_ignored(self):
        keep = self.write("projects/keep")
        (self.home / ".cache").mkdir()
        (self.home / ".cache/thumbnails").symlink_to(keep.parent)
        self.run_clean(Thumbnails())
        self.assertTrue(keep.exists())

    def test_running_browser_is_left_alone(self):
        page = self.write(".cache/google-chrome/Default/Cache/1")
        self.process(1, "chrome")
        report = self.run_clean(BrowserCache())
        self.assertTrue(page.exists())
        self.assertIn("close Google Chrome", report.skipped[0][2])

    def test_open_cache_is_left_alone(self):
        busy = self.write(".cache/editor/index")
        idle = self.write(".cache/other/index")
        self.process(1, "editor", busy)
        self.run_clean(AppCaches())
        self.assertTrue(busy.exists())
        self.assertFalse(idle.exists())

    def test_app_caches_skip_folders_of_other_rules(self):
        for name in ("pip", "thumbnails", "google-chrome", "mozilla", "sublime-text"):
            self.write(f".cache/{name}/f")
        self.assertEqual([i.key for i in AppCaches().scan(self.ctx)], ["sublime-text"])

    def test_trash_is_emptied_before_new_things_arrive(self):
        self.write(".local/share/Trash/files/old")
        self.write(".local/share/Trash/info/old.trashinfo")
        installer = self.write("Downloads/tool.deb")
        report = self.run_clean(InstallerFiles(), Trash())
        trash = self.home / ".local/share/Trash"
        self.assertFalse(installer.exists())
        self.assertEqual([p.name for p in (trash / "files").iterdir()], ["tool.deb"])
        self.assertIn(f"Path={installer}", (trash / "info/tool.deb.trashinfo").read_text())
        self.assertGreater(report.trashed, 0)
        self.assertGreater(report.freed, 0)

    def test_trash_keeps_both_files_with_one_name(self):
        for _ in range(2):
            self.write("Downloads/tool.deb")
            self.run_clean(InstallerFiles())
        names = sorted(p.name for p in (self.home / ".local/share/Trash/files").iterdir())
        self.assertEqual(names, ["tool.deb", "tool.deb.2"])


class Leftovers(FakeSystem):
    def test_packages_and_kernels(self):
        for version in ("6.0", "7.0", "custom"):
            self.write(self.root / f"usr/lib/modules/{version}/m")
        self.assertEqual([i.key for i in OldKernelFolders().scan(self.ctx)], ["linux-modules-6.0"])
        self.assertEqual([i.key for i in PackageLeftovers().scan(self.ctx)], ["cups"])
        self.assertEqual(UnusedPackages().scan(self.ctx)[0].size, 100 * 1024)

    def test_broken_launchers(self):
        self.write(self.root / "usr/bin/here")
        (self.root / "usr/bin/here").chmod(0o755)
        for name, command in (("ok", "env A=1 here %U"), ("gone", '"/opt/gone/run" %f')):
            self.write(f".local/share/applications/{name}.desktop", f"[Desktop Entry]\nExec={command}\n")
        self.assertEqual([i.label for i in BrokenLaunchers().scan(self.ctx)], ["gone.desktop"])
        self.assertEqual(exec_program("env -u X A=1 app --flag"), "app")

    def test_broken_services(self):
        units = self.root / "etc/systemd/system"
        units.mkdir(parents=True)
        (units / "gone.service").symlink_to("/usr/lib/systemd/system/gone.service")
        (units / "masked.service").symlink_to("/dev/null")
        self.write(self.root / "dev/null", b"")
        self.assertEqual([i.label for i in BrokenServices().scan(self.ctx)], ["gone.service"])

    def test_snap_data(self):
        self.write("snap/firefox/common/f")
        self.write("snap/removed/common/f")
        self.assertEqual([i.key for i in SnapLeftovers().scan(self.ctx)], ["removed"])
        self.ctx.run = lambda args: None
        self.assertEqual(SnapLeftovers().scan(self.ctx), [])


class SystemRules(FakeSystem):
    def test_parsing(self):
        self.assertEqual(JournalLogs().scan(self.ctx)[0].size, 824 * 1024**2)
        self.assertEqual([i.key for i in OldSnaps().scan(self.ctx)], ["firefox:8"])

    def test_temp_files_must_be_old_and_idle(self):
        old, busy, new = (self.write(self.root / "tmp" / n) for n in ("old", "busy", "new"))
        self.write(self.root / "tmp/.X0-lock")
        os.utime(old, (0, 0))
        self.process(1, "app", busy)
        self.assertEqual(TempFiles().scan(self.ctx), [])  # an old change date can be unpacked
        later = time.time() + 30 * 86400
        os.utime(new, (later, later))
        with mock.patch("cocleaner.rules.system.time.time", lambda: later):
            self.assertEqual([i.label for i in TempFiles().scan(self.ctx)], [str(old)])

    def test_system_rules_are_never_cleaned_here(self):
        deb = self.write(self.root / "var/cache/apt/archives/a.deb")
        from cocleaner.rules.system import AptCache

        report = self.run_clean(AptCache())
        self.assertTrue(deb.exists())
        self.assertEqual(report.skipped[0][2], "needs root")


class Cli(FakeSystem):
    def output(self, *args, answer=None):
        out = io.StringIO()
        with mock.patch("cocleaner.cli.main._context", lambda uid: self.context()), \
             mock.patch("cocleaner.cli.main.target_uid", os.getuid), \
             mock.patch("cocleaner.cli.main.helper.client", lambda *_: lambda actions: {}), \
             mock.patch("builtins.input", lambda _: answer), redirect_stdout(out):
            code = main(list(args))
        return code, out.getvalue()

    def test_clean_is_a_dry_run_until_apply_and_yes(self):
        thumb = self.write(".cache/thumbnails/a")
        self.assertIn("Dry run", self.output("clean")[1])
        self.assertEqual(self.output("clean", "--apply", answer="n")[0], 1)
        self.assertTrue(thumb.exists())
        self.output("clean", "--apply", answer="y")
        self.assertFalse(thumb.exists())

    def test_default_clean_leaves_review_items(self):
        package = self.write(".cache/pip/f")
        self.output("clean", "--apply", "--yes")
        self.assertTrue(package.exists())

    def test_scan_runs(self):
        self.write(".cache/pip/f")
        code, text = self.output("scan", "--details", "--expert")
        self.assertEqual(code, 0)
        self.assertIn("Developer caches", text)

    def test_control_characters_are_hidden(self):
        self.assertEqual(printable("a\x1b[2Jb\n"), "a?[2Jb?")


class MoreLeftovers(FakeSystem):
    def test_orphaned_data_needs_proof_of_removal(self):
        self.write(self.root / "var/log/dpkg.log", "2026-01-01 10:00:00 remove coolapp:amd64 1.0 <none>\n")
        for name in ("coolapp", "unknown", "oldlib"):
            self.write(f".config/{name}/settings")
        self.assertEqual([i.label for i in OrphanedData().scan(self.ctx)], ["~/.config/coolapp"])

    def test_opt_folder_with_a_launcher_is_left_out(self):
        for name in ("used", "stray"):
            self.write(self.root / f"opt/{name}/run")
        self.write(".local/share/applications/u.desktop", "[Desktop Entry]\nExec=/opt/used/run\n")
        self.ctx.run = lambda args: None
        self.assertEqual([i.key for i in OptFolders().scan(self.ctx)], ["stray"])

    def test_unused_sources(self):
        sources = self.root / "etc/apt/sources.list.d"
        lists = self.root / "var/lib/apt/lists"
        for host, package in (("a.example", "oldlib"), ("b.example", "nothere")):
            self.write(sources / f"{host}.list", f"deb https://{host}/apt stable main\n")
            self.write(lists / f"{host}_apt_dists_stable_main_Packages", f"Package: {package}\n")
        self.write(sources / "c.list", "deb https://c.example/apt stable main\n")
        rule = UnusedSources()
        items = rule.scan(self.ctx)
        self.assertEqual([i.key for i in items], ["b.example.list"])
        self.assertEqual(rule.apply_all(self.ctx, items), {})
        self.assertTrue((sources / "b.example.list.disabled").exists())

    def test_never_touch_list(self):
        self.write(".cache/editor/index")
        self.ctx.settings = Settings(exclude=[str(self.home / ".cache/editor")])
        report = self.run_clean(AppCaches())
        self.assertEqual(len(report.skipped), 1)
        self.assertTrue((self.home / ".cache/editor/index").exists())


class RootActions(FakeSystem):
    """Rules the helper applies, with commands recorded instead of run."""

    def setUp(self):
        super().setUp()
        self.calls = []
        self.ctx.act = self.calls.append

    def test_kernel_folder_goes_but_usr_stays_protected(self):
        folder = self.root / "usr/lib/modules/6.0"
        self.write(folder / "modules.dep")
        rule = OldKernelFolders()
        items = rule.scan(self.ctx)
        self.ctx.run = lambda args: None
        self.assertEqual(rule.apply_all(self.ctx, items), {})
        self.assertEqual(self.calls, [["dpkg", "--purge", "linux-modules-6.0"]])
        self.assertFalse(folder.exists())

    def test_unused_packages_stop_if_more_would_go(self):
        rule = UnusedPackages()
        items = rule.scan(self.ctx)
        self.ctx.run = lambda args: "Purg oldlib [1]\nPurg surprise [1]\n"
        self.assertIn("surprise", rule.apply_all(self.ctx, items)["oldlib"])
        self.assertEqual(self.calls, [])

    def test_remove_package_refuses_bad_names(self):
        for source, name in (
            ("apt", "missing"), ("apt", "-o=x"), ("apt", "cups"), ("snap", "snapd"),
            ("snap", "--purge"), ("flatpak", "--all"), ("other", "x"),
        ):
            with self.assertRaises(ActionError, msg=name):
                remove_package(self.ctx, source, name, [])
        self.assertEqual(self.calls, [])

    def test_remove_package_refuses_vital_ones(self):
        self.ctx.run = lambda args: (
            "Purg oldlib [1]\nRemv ubuntu-desktop [1]\n" if args[0] == "apt-get" else fake_run(args)
        )
        with self.assertRaises(ActionError):
            remove_package(self.ctx, "apt", "oldlib", ["oldlib", "ubuntu-desktop"])
        self.assertEqual(self.calls, [])

    def test_helper_acts_only_on_its_own_findings(self):
        crash = self.write(self.root / "var/crash/a.crash")
        other = self.write(self.root / "etc/passwd")
        with mock.patch.object(helper_main, "_send"):
            helper_main._clean(self.ctx, {"rule": "crash-reports", "keys": [str(crash), str(other)]})
            with self.assertRaises(ValueError):
                helper_main._clean(self.ctx, {"rule": "thumbnails", "keys": []})
        self.assertFalse(crash.exists())
        self.assertTrue(other.exists())


class Uninstalling(FakeSystem):
    def setUp(self):
        super().setUp()
        self.app = App("apt", "cool-editor", "Cool Editor", names={"cooleditor"}, programs={"cool"})

    def test_data_matching(self):
        self.write(".config/cool-editor/a")
        self.write(".config/cool-editor-old/a")
        self.write(".config/firefox/a")
        self.write("cool-editor/my-work")
        sure, maybe = find_data(self.ctx, self.app, [self.app])
        self.assertEqual([i.label for i in sure], ["~/.config/cool-editor"])
        self.assertEqual([i.label for i in maybe], ["~/.config/cool-editor-old"])

    def test_sign_out_warning(self):
        from cocleaner.apps import sign_out_warning

        self.write(".cache/cool-editor/a")
        warn = lambda app: sign_out_warning(self.ctx, app, find_data(self.ctx, self.app, [self.app])[0])
        self.assertEqual(warn(self.app), "")
        self.write(".config/cool-editor/a")
        self.assertIn("signs you out of Cool Editor", warn(self.app))
        self.assertIn("every website", warn(App("snap", "firefox", "Firefox", names={"firefox"})))

    def test_dot_folder_of_a_namesake_tool_is_not_preselected(self):
        app = App("apt", "cool-desktop", "Cool", names={"cool", "cooldesktop"}, programs={"cool-desktop"})
        for folder in (".cool", ".cool-desktop", ".config/cool"):
            self.write(f"{folder}/a")
        sure, maybe = find_data(self.ctx, app, [app])
        self.assertEqual({i.label for i in sure}, {"~/.cool-desktop", "~/.config/cool"})
        self.assertEqual([i.label for i in maybe], ["~/.cool"])

    def test_shared_data_is_locked(self):
        self.write(".config/cool-editor/a")
        other = App("snap", "x", "Other", names={"cooleditor"})
        sure, _ = find_data(self.ctx, self.app, [self.app, other])
        self.assertIn("Other", sure[0].blocked)

    def test_data_stays_when_the_package_cannot_go(self):
        data = self.write(".config/cool-editor/a")
        self.ctx.run = lambda args: "Purg cool-editor [1]\n" if args[0] == "apt-get" else fake_run(args)
        plan = make_plan(self.ctx, self.app)
        sure, _ = find_data(self.ctx, self.app, [self.app])
        with self.assertRaises(ActionError):
            uninstall(self.ctx, self.app, plan, sure, False, lambda a: {("uninstall", "cool-editor"): "broken"})
        self.assertTrue(data.exists())
        report = uninstall(self.ctx, self.app, plan, sure, False, lambda a: {("uninstall", "cool-editor"): ""})
        self.assertEqual(report.skipped, [])
        self.assertFalse(data.exists())
        self.assertTrue((self.home / ".local/share/Trash/files/cool-editor/a").exists())

    def test_appimage(self):
        image = self.write("Applications/Tool-1.2-x86_64.AppImage")
        self.write(".local/share/applications/tool.desktop", f"[Desktop Entry]\nName=Tool\nExec={image}\n")
        app = next(a for a in list_apps(self.ctx) if a.source == "appimage")
        self.assertEqual((app.name, len(app.files)), ("Tool", 2))
        uninstall(self.ctx, app, make_plan(self.ctx, app), [], False, lambda a: {})
        self.assertFalse(image.exists())


class Memory(FakeSystem):
    def proc(self, pid, name, uid=1000, scope=True, parent=1):
        return memory.Process(pid, "1", parent, uid, name, f"/usr/bin/{name}", scope, 1000)

    def test_only_own_apps_can_be_closed(self):
        found = [
            self.proc(1, "editor"), self.proc(2, "mysqld", uid=0), self.proc(3, "gnome-shell"),
            self.proc(4, "service", scope=False), self.proc(5, "unknown"),
        ]
        apps = [App("apt", n, n.title(), programs={n}) for n in ("editor", "mysqld", "service", "gnome-shell")]
        self.assertEqual([g.name for g in memory.group(found, 1000, apps) if g.closable], ["Editor"])
        self.assertFalse(any(g.closable for g in memory.group(found, 0, apps)))

    def test_swap_guard(self):
        def info(available):
            self.write(
                self.root / "proc/meminfo",
                f"MemTotal: 9000000 kB\nMemAvailable: {available} kB\nSwapTotal: 4000000 kB\nSwapFree: 2000000 kB\n",
            )
        info(2_500_000)
        self.assertIn("not enough", memory.swap_problem(self.ctx))
        info(6_000_000)
        self.assertEqual(memory.swap_problem(self.ctx), "")

    def test_close_real_child(self):
        import subprocess

        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(child.kill)
        real = Context(self.home, Path("/"), fake_run)
        target = [p for p in memory.processes(real, sizes=False) if p.pid == child.pid]
        self.assertEqual(memory.close(real, target, wait=3), [])
        child.wait()


class Preferences(FakeSystem):
    def test_bad_values_fall_back(self):
        found = Settings.parse({"temp_days": -5, "journal_mb": "x", "exclude": ["rel", "/abs"], "expert": 1})
        self.assertEqual((found.temp_days, found.journal_mb, found.exclude, found.expert), (1, 200, ["/abs"], False))
        found.save(self.home)
        self.assertEqual(Settings.load(self.home), found)


class Update(FakeSystem):
    VERSION = "99.0.0"

    def answer(self, **changes):
        name = update.FILE.format(self.VERSION)
        asset = {"name": name, "browser_download_url": f"{update.FILES}v{self.VERSION}/{name}", "digest": "sha256:" + "a" * 64}
        return {"tag_name": f"v{self.VERSION}", "assets": [{**asset, **changes}]}

    def test_only_our_own_files_with_a_checksum(self):
        self.assertTrue(update.is_newer(update.parse(self.answer())))
        for bad in (
            {"digest": None}, {"digest": "md5:1"}, {"name": "other.deb"},
            {"browser_download_url": "https://example.com/" + update.FILE.format(self.VERSION)},
        ):
            self.assertIsNone(update.parse(self.answer(**bad)), bad)
        for bad in (None, [], {}, {"tag_name": "v1.0"}, {"tag_name": "v1.0.0;rm"}):
            self.assertIsNone(update.parse(bad))

    def test_version_order(self):
        self.assertGreater(update.number("1.10.0"), update.number("1.9.9"))
        self.assertFalse(update.is_newer(update.Release(update.__version__, "", "")))
        self.assertFalse(update.is_newer(update.Release("0.0.1", "", "")))

    def test_asks_once_a_day(self):
        memory = self.home / "state/update.json"
        release = update.parse(self.answer())
        with mock.patch.object(update, "latest", return_value=release) as ask:
            self.assertEqual([update.find(memory) for _ in range(3)], [release] * 3)
            self.assertEqual(ask.call_count, 1)
            with mock.patch.object(update.time, "time", return_value=time.time() + 90_000):
                update.find(memory)
            self.assertEqual(ask.call_count, 2)

    def fetch(self, data, sha256):
        answer = mock.MagicMock(headers={"Content-Length": str(len(data))})
        answer.__enter__.return_value = answer
        answer.read.side_effect = [data, b""]
        with mock.patch.object(update, "_open", return_value=answer):
            return update.download(update.Release(self.VERSION, "", sha256), self.home)

    def test_damaged_download_is_refused(self):
        data = b"setup"
        self.assertEqual(self.fetch(data, hashlib.sha256(data).hexdigest()).read_bytes(), data)
        with self.assertRaises(ActionError):
            self.fetch(data, "b" * 64)

    def test_helper_decides_for_itself(self):
        from cocleaner.update import install_as_root

        ours = update.parse(self.answer())
        acted = []
        self.ctx.act = acted.append
        fetched = mock.patch.object(update, "download", side_effect=lambda _, folder, __: folder / "x.deb")
        for found, asked, package in (
            (update.Release("0.0.1", "", ""), "0.0.1", "cocleaner"), (ours, "98.0.0", "cocleaner"), (ours, self.VERSION, "evil"),
        ):
            self.ctx.run = lambda _, name=package: f"Package: {name}\nVersion: {self.VERSION}\n"
            with mock.patch.object(update, "latest", return_value=found), fetched, self.assertRaises(ActionError):
                install_as_root(self.ctx, asked, lambda _: None)
        self.assertEqual(acted, [])
        self.ctx.run = lambda _: f"Package: cocleaner\nVersion: {self.VERSION}\n"
        with mock.patch.object(update, "latest", return_value=ours), fetched:
            install_as_root(self.ctx, self.VERSION, lambda _: None)
        self.assertEqual(acted[0][:2], ["apt-get", "install"])


if __name__ == "__main__":
    unittest.main()

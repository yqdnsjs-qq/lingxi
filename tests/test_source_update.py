"""源码更新的合并、冲突、目录边界及恢复测试。"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from app import source_update as su


class SourceUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "app/static").mkdir(parents=True)
        self.page = b'<script src="/static/app.111111111111.js"></script>'
        self.old = {"main.js": b"old\n", su.PAGE: self.page, "app/version.py": b"VERSION='1'\n"}
        self.new = {**self.old, "main.js": b"new\n", "app/version.py": b"VERSION='2'\n"}
        (self.root / su.PAGE).write_bytes(self.page)
        (self.root / "app/static/app.111111111111.js").write_bytes(b"old\n")
        (self.root / "app/version.py").write_bytes(self.old["app/version.py"])
        self.server = Mock()
        self.server.write_file.side_effect = lambda path, data: path.write_bytes(data)
        self.server.health.return_value = None

    def test_merge_and_conflict(self):
        original = b"a\nb\nc\nd\ne\n"
        self.assertEqual(su.merge("file.py", b"A\nb\nc\nd\ne\n", original, b"a\nb\nc\nd\nE\n"),
                         b"A\nb\nc\nd\nE\n")
        with self.assertRaises(su.UpdateError):
            su.merge("file.py", b"mine", b"old", b"other")

    def test_window_files(self):
        src = self.root / "app/source_update.py"
        src.write_bytes(b"# same")
        release = {**self.new, "app/source_update.py": b"# same",
                   "app/LingxiWindow.cs": b"// test", "start.bat": b"@echo off",
                   "app/webview.nupkg": b"fixture"}
        changes = su.plan(self.root, self.old, release)
        self.assertIn("app/LingxiWindow.cs", changes)
        self.assertIn("app/webview.nupkg", changes)
        self.assertIn("start.bat", changes)
        self.assertNotIn("app/source_update.py", changes)
        src.write_bytes(b"# changed")
        with self.assertRaises(su.UpdateError):
            su.plan(self.root, self.old, release)

    def test_private_paths(self):
        for name in ("user.bat", "run/other.py", "app/other.nupkg", "config.ini", "data/index/index.db", "../app/abc.py", ".git/config",
                     "run/deploy/sync_db.py", "app/../config.ini", "venv/Scripts/python.exe"):
            with self.assertRaises(su.UpdateError):
                su.plan(self.root, self.old, {**self.new, name: b"bad"})

    def test_mismatched_script(self):
        changes = su.plan(self.root, self.old, self.new)
        active = "app/static/" + su.ENTRY.search(changes[su.PAGE][1])[1].decode()
        self.assertEqual(changes[active], (None, b"new\n"))
        self.assertEqual(changes["app/static/app.111111111111.js"], (b"old\n", b"old\n"))

    def job(self):
        return {name: (su.digest(before), after) for name, (before, after) in
                su.plan(self.root, self.old, self.new).items()}

    def test_changed_during_download(self):
        job = self.job()
        (self.root / "app/version.py").write_bytes(b"mine")
        with self.assertRaises(su.UpdateError):
            su.apply(self.root, job, 1, "1", "2", self.server)
        self.server.stop_service.assert_not_called()

    def test_restore_when_restart_fails(self):
        self.server.restart.side_effect = [RuntimeError("模拟失败"), None]
        with self.assertRaises(RuntimeError):
            su.apply(self.root, self.job(), 1, "1", "2", self.server)
        self.assertEqual((self.root / su.PAGE).read_bytes(), self.page)
        self.assertEqual((self.root / "app/version.py").read_bytes(), self.old["app/version.py"])
        self.assertEqual(len(list((self.root / "app/static").glob("*.js"))), 1)
        self.server.restart.assert_called_with(self.root, 1, "1")


"""隔离的更新测试。使用回环请求和临时账号，不启动真正的安装程序。"""
from contextlib import closing
import hashlib
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
import uvicorn

from app import updates as up

PAYLOAD = b"fixture setup"
NAME = "lingxi-v4.10.0-setup.exe"
ASSET = dict(name=NAME, size=len(PAYLOAD), state="uploaded",
             browser_download_url=f"https://github.com/{up.REPO}/releases/download/v4.10.0/{NAME}",
             digest="sha256:" + hashlib.sha256(PAYLOAD).hexdigest())
SOURCE_PAYLOAD = b"fixture source"
SOURCE_NAME = "lingxi-v4.10.0-source.zip"
SOURCE_ASSET = dict(name=SOURCE_NAME, size=len(SOURCE_PAYLOAD), state="uploaded",
                    browser_download_url=f"https://github.com/{up.REPO}/releases/download/v4.10.0/{SOURCE_NAME}",
                    digest="sha256:" + hashlib.sha256(SOURCE_PAYLOAD).hexdigest())
RELEASE = dict(tag_name="v4.10.0", draft=False, prerelease=False, assets=[ASSET])


@patch.object(up, "VERSION", "4.1.0")
@patch.object(up, "_latest", return_value=None)
class UpdatesTest(unittest.TestCase):
    # _latest 的默认桩在 test_install 里换成按 RELEASE 解析的结果；
    # 必须在启动服务前就生效，否则后台 monitor 线程会先拿到真实发布页并写入缓存。
    def test_release(self, _latest):
        self.assertTrue(up._parse(RELEASE)["available"])
        for tag in ("4.1", "v4.1.0", "v4.0.0"):
            self.assertFalse(up._parse(dict(RELEASE, tag_name=tag))["available"])
        for change in (dict(draft=True), dict(prerelease=True), dict(tag_name="v5.0.0-beta")):
            with self.assertRaises(ValueError):
                up._parse(dict(RELEASE, **change))
        for change in (dict(digest=""), dict(size=0), dict(browser_download_url="https://example.org")):
            self.assertIsNone(up._parse(dict(RELEASE, assets=[dict(ASSET, **change)]))["asset"])
        # 两条更新通道各用各的附件：setup.exe 给 EXE 安装版，source.zip 给源码版。
        self.assertIsNone(up._parse(RELEASE)["source"])
        both = up._parse(dict(RELEASE, assets=[ASSET, SOURCE_ASSET]))
        self.assertEqual(both["asset"][0], ASSET["browser_download_url"])
        self.assertEqual(both["source"][0], SOURCE_ASSET["browser_download_url"])
        for change in (dict(digest=""), dict(size=0), dict(browser_download_url="https://example.org")):
            broken = up._parse(dict(RELEASE, assets=[ASSET, dict(SOURCE_ASSET, **change)]))
            self.assertIsNone(broken["source"])
            self.assertIsNotNone(broken["asset"])

    def test_modes(self, _latest):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(up, "ROOT", root):
                self.assertEqual(up._install_mode(), "exe")
                (root / ".git").mkdir()
                self.assertEqual(up._install_mode(), "source")
                (root / "run").mkdir()
                (root / "run/install_mode.txt").write_text("exe\n", encoding="utf-8")
                self.assertEqual(up._install_mode(), "exe")
                (root / "run/install_mode.txt").unlink()
                (root / "installer").mkdir()
                (root / "installer/build.py").touch()
                (root / "installer/launcher.py").touch()
                self.assertEqual(up._install_mode(), "source")

    @unittest.skipUnless(os.name == "nt", "安装程序仅适用于 Windows")
    def test_install(self, _latest):
        # 系统临时目录可能含安装启动器不支持的命令行符号。
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            for name in ("run/deploy/sync_db.py", "start.bat", "venv/Scripts/python.exe"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
            cfg = SimpleNamespace(db_path=root / "test.db")
            auth = up.Auth(cfg.db_path)
            auth.init()
            users = []
            for role in ("admin", "user"):
                pwd = secrets.token_hex(16)
                auth.create_user(role, pwd, role)
                users.append(auth.login(role, pwd))
            _latest.return_value = up._parse(RELEASE)
            app = FastAPI()
            app.include_router(up.create_router(cfg))
            server = uvicorn.Server(uvicorn.Config(app, log_level="error", proxy_headers=False))
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                host, port = sock.getsockname()
                thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                thread.start()
                try:
                    for _ in range(100):
                        if server.started:
                            break
                        time.sleep(.05)
                    self.assertTrue(server.started)
                    def call(path="install?version=4.10.0", who=0, **headers):
                        user = users[who]
                        request_headers = {"Cookie": up.COOKIE_NAME + "=" + user["token"],
                                           up.CSRF_HEADER: user["csrf"], "Origin": f"http://{host}:{port}"}
                        with closing(HTTPConnection(host, port, timeout=5)) as conn:
                            conn.request("GET" if path == "check" else "POST", "/api/updates/" + path,
                                         headers={**request_headers, **headers})
                            res = conn.getresponse()
                            return res.status, json.loads(res.read())

                    _latest.return_value = up._parse(RELEASE)
                    with (patch.object(up, "ROOT", root),
                          patch.object(up, "_open", side_effect=[BytesIO(b"X" * len(PAYLOAD)), BytesIO(PAYLOAD)]),
                          patch.object(up.tempfile, "mkdtemp", return_value=str(root / "package")),
                          patch.object(up.subprocess, "Popen") as launch):
                        self.assertTrue(call("check")[1]["available"])
                        self.assertEqual(call(who=1)[0], 403)
                        self.assertEqual(call(**{up.CSRF_HEADER: ""})[0], 403)
                        self.assertEqual(call(Origin="https://example.org")[0], 403)
                        self.assertEqual(call(**{"X-Forwarded-For": "127.0.0.1"})[0], 403)
                        self.assertEqual(call("install?version=4.0.0")[0], 409)
                        app.state.kb_busy = 1
                        self.assertEqual(call()[0], 409)
                        app.state.kb_busy = 0
                        (root / "package").mkdir()
                        self.assertEqual(call()[0], 502)
                        launch.assert_not_called()
                        (root / "package").mkdir()
                        self.assertEqual(call()[0], 200)
                        self.assertEqual(launch.call_args.args[0][1:], ["-Target", str(root)])
                        self.assertEqual(call()[0], 409)
                        launch.assert_called_once()
                        (root / ".git").mkdir()
                        self.assertEqual(call()[0], 403)
                finally:
                    server.should_exit = True
                    thread.join(5)


if __name__ == "__main__":
    unittest.main()

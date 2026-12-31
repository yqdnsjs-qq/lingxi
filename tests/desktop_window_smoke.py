"""在临时副本双击两次，验证窗口、托盘、进程和服务。使用本机已安装的运行环境与只读模型。"""
import ctypes as ct
from ctypes import wintypes as wt
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import venv

import psutil

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from app.desktop_window import sdk
from app.config import Config

user = ct.windll.user32
callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def wait(fn, seconds=15):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = fn()
        if result:
            return result
        time.sleep(.15)
    raise AssertionError("等待超时：" + str(fn))


def windows(root, title):
    matches = []
    @callback
    def visit(hwnd, data):
        text = ct.create_unicode_buffer(256)
        user.GetWindowTextW(hwnd, text, 256)
        if text.value == title and user.IsWindowVisible(hwnd):
            pid = wt.DWORD()
            user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            try:
                if Path(psutil.Process(pid.value).exe()).is_relative_to(root):
                    matches.append(hwnd)
            except psutil.Error:
                pass
        return True
    user.EnumWindows(visit, 0)
    return matches


def choose(window, index):
    # 与标题栏的关闭按钮相同，直接发 WM_CLOSE 会被识别为任务管理器结束进程。
    assert user.PostMessageW(window, 0x112, 0xF060, 0)
    box = wait(lambda: windows(root, "关闭灵犀"))[0]
    buttons = []
    @callback
    def visit(hwnd, data):
        name = ct.create_unicode_buffer(128)
        user.GetClassNameW(hwnd, name, 128)
        if "BUTTON" in name.value.upper():
            rect = wt.RECT()
            user.GetWindowRect(hwnd, ct.byref(rect))
            buttons.append((rect.top, hwnd))
        return True
    user.EnumChildWindows(box, visit, 0)
    assert len(buttons) == 4, buttons
    time.sleep(.4)
    user.PostMessageW(sorted(buttons)[index][1], 0xf5, 0, 0)
    wait(lambda: not user.IsWindow(box))


def call(path="/health"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET" if path == "/health" else "POST", path)
        res = conn.getresponse()
        assert res.status == 200, res.status
        return json.loads(res.read())
    except OSError:
        return None
    finally:
        conn.close()


def start():
    return subprocess.Popen(["wscript.exe", "//nologo", str(root / "启动灵犀.vbs")],
                            cwd=root, env={**os.environ, "EG2_LAZY_DELAY": "240", "EG2_PORT": str(port)})


def check():
    main = lambda: windows(root, "宇之语 · 灵犀 · 本地文件与知识中枢")
    runs = [start(), start()]
    pid = wait(call, 120)["pid"]
    assert all(p.wait(timeout=45) == 0 for p in runs)
    window = wait(main)[0]
    time.sleep(3)
    assert main() == [window] and call()["pid"] == pid
    assert (root / "logs/server.log").read_bytes().count("服务启动".encode("gbk")) == 1
    print("两次冷启动只启动一次服务，进程号", pid, flush=True)
    other = subprocess.run([str(root / "venv/Scripts/python.exe"), "app/server.py"],
                           cwd=root, capture_output=True, timeout=30,
                           env={**os.environ, "PYTHONUTF8": "1", "EG2_PORT": str(port)})
    assert other.returncode == 0 and "已在运行".encode() in other.stdout
    assert call()["pid"] == pid
    print("直接重复启动后端也被拦截", flush=True)
    choose(window, 3)
    assert main() == [window]
    choose(window, 1)
    wait(lambda: not main())
    assert user.IsWindow(window) and call()["pid"] == pid
    assert start().wait(15) == 0
    wait(lambda: main() == [window])
    print("取消、隐藏及双击恢复原窗口通过", flush=True)
    choose(window, 0)
    wait(lambda: not user.IsWindow(window))
    assert call("/api/ui-leaving")["keep_running"]
    time.sleep(32)
    assert call()["pid"] == pid
    assert start().wait(15) == 0
    window = wait(main)[0]
    assert call()["pid"] == pid
    print("关闭窗口后经过旧停服时间，再开仍是原服务", flush=True)
    choose(window, 2)
    wait(lambda: not user.IsWindow(window) and not psutil.pid_exists(pid), 50)
    assert not call() and not (root / "run/server.pid").exists()
    print("彻底退出后窗口、进程、端口、进程记录均已释放")


if __name__ == "__main__":
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    root = Path(tempfile.mkdtemp(dir=BASE / ".cache", prefix="window-test-"))
    print(root, port, flush=True)
    shutil.copytree(BASE / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__", "*.bak*"))
    shutil.copyfile(sdk(), root / "app/webview.nupkg")
    for name in ("启动灵犀.vbs", "start.bat"):
        shutil.copyfile(BASE / name, root / name)
    (root / "run/deploy").mkdir(parents=True)
    (root / "run/deploy/sync_db.py").write_text('ROLE = "builder"\n', "utf8")
    (root / "config.ini").write_text(
        f"[server]\nhost = 127.0.0.1\nport = {port}\nopen_browser = yes\n"
        f"[search]\nauto_scan_on_start = no\n[model]\ndevice = cpu\nmodality = text\n"
        f"model_dir = {Config().model_dir.as_posix()}\n", "utf8")
    venv.EnvBuilder(with_pip=False).create(root / "venv")
    (root / "venv/Lib/site-packages/fixture.pth").write_text(str(BASE / "venv/Lib/site-packages") + "\n")
    try:
        check()
    finally:
        for mode in ("--close", "--shutdown"):
            subprocess.run([str(root / "venv/Scripts/python.exe"), "app/desktop_window.py", mode], cwd=root,
                           env={**os.environ, "EG2_PORT": str(port)}, timeout=50)


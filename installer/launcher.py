"""灵犀 Windows 安装程序。只写入发布清单中的程序文件。"""
from __future__ import annotations

import argparse
import configparser
import ctypes
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile, ZIP_DEFLATED


def health(port: int, stop: bool = False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST" if stop else "GET", "/admin/shutdown" if stop else "/health")
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("目标端口有其他服务，请检查设置。")
        return json.loads(response.read(65536))
    except ConnectionRefusedError:
        return None
    finally:
        conn.close()


def stop_service(root: Path, port: int, old: str) -> bool:
    info = health(port)
    if info is None:
        return False
    pid = root / "run/server.pid"
    if (not pid.is_file() or info.get("version") != old
            or pid.read_text("ascii").strip() != str(info.get("pid"))):
        raise RuntimeError("端口上的服务与所选目录不符。请先手动停止灵犀。")
    print("正在等待旧服务退出…", flush=True)
    health(port, True)
    for _ in range(120):
        time.sleep(.5)
        if not pid.exists() and health(port) is None:
            return True
    raise RuntimeError("服务仍在运行，没有覆盖程序。请等待任务结束后重试。")


def restart(root: Path, port: int, version: str):
    print("正在启动灵犀…", flush=True)
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if getattr(sys, "frozen", False):
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(Path(os.environ["SystemRoot"]) / "System32/cmd.exe"),
                      "/d", "/c", r"app\run_server.bat"], cwd=root, env=env,
                     creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        time.sleep(1)
        try:
            info = health(port)
            if info and info["version"] == version:
                print("灵犀已重启，当前版本", version)
                return
        except OSError:
            pass
    raise RuntimeError("未能确认新版启动，请查看安装目录中的 logs 文件夹。")


def write_file(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def install(root: Path, package: ZipFile, args) -> None:
    version = package.read("VERSION").decode("ascii").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("安装包版本异常。")
    marker = root / "app/version.py"
    if root.parent == root or (root / ".git").exists() or re.search(r'[&|<>^%!"()]', str(root)):
        raise ValueError("请选择普通安装目录，避免源码目录和含特殊符号的路径。")
    if not marker.exists() and root.exists() and any(root.iterdir()):
        raise ValueError("首次安装请选择空文件夹。升级时请选择含有 app 文件夹的灵犀目录。")
    old = ""
    if marker.is_file():
        match = re.search(r'(?m)^VERSION\s*=\s*"(\d+\.\d+\.\d+)"', marker.read_text("utf-8-sig"))
        if not match:
            raise ValueError("无法辨认旧版本，请检查目录。")
        old = match[1]
        if tuple(map(int, old.split("."))) > tuple(map(int, version.split("."))):
            raise ValueError("当前版本较新，已取消降级。")
        if old == version and not args.Force:
            print("已安装当前版本。")
            return
    print("安装位置", root, "版本", old or "首次安装", "→", version, flush=True)
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    cfg.read(root / "config.ini", encoding="utf-8-sig")
    port = int(os.environ.get("EG2_PORT") or cfg.get("server", "port", fallback="8199"))
    items = {name: package.read(name) for name in package.namelist() if not name.endswith("/")}
    # 明确标记为 EXE 安装版，一键更新只走安装程序通道，不再靠目录特征猜测。
    items["run/install_mode.txt"] = b"exe\n"
    if not (root / "config.ini").exists():
        items["config.ini"] = items["config.example.ini"]
    role = "run/deploy/sync_db.py"
    if not (root / role).exists():
        items[role] = b'ROLE = "builder"\n'
    for name in items:
        path = root / name
        if not path.resolve().is_relative_to(root) or path.resolve() != path:
            raise ValueError("目标路径含外部链接，已停止安装。")
    for folder in ("logs", "run", "backups", ".cache/tmp"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    previous = {}
    if old:
        backup = root / "backups" / ("upgrade-v" + old + datetime.now().strftime("-%Y%m%d-%H%M%S-%f.zip"))
        print("备份旧程序", backup, flush=True)
        for name in items:
            if (root / name).is_file():
                previous[name] = (root / name).read_bytes()
        with ZipFile(backup, "x", ZIP_DEFLATED) as z:
            for name, data in previous.items():
                z.writestr(name, data)
        with ZipFile(backup) as z:
            if z.testzip():
                raise RuntimeError("未能验证程序备份，已取消安装。")
    running = bool(old) and stop_service(root, port, old)
    written = []
    try:
        for name, data in items.items():
            write_file(root / name, data)
            written.append(name)
    except Exception:
        for name in reversed(written):
            if name in previous:
                write_file(root / name, previous[name])
            else:
                (root / name).unlink(missing_ok=True)
        if running and not args.NoStart:
            restart(root, port, old)
        raise
    if running and not args.NoStart:
        restart(root, port, version)
    print("已安装灵犀", version)
    if not (root / "venv/Scripts/python.exe").exists():
        print("请在安装目录双击 setup.bat 准备运行环境和模型，完成后双击 start.bat。")
    elif not running:
        print("请双击 start.bat 启动灵犀。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-Target", default=os.environ.get("LINGXI_HOME"))
    parser.add_argument("-NoStart", "--no-start", action="store_true", dest="NoStart")
    parser.add_argument("-Force", action="store_true")
    args = parser.parse_args()
    interactive = len(sys.argv) == 1
    try:
        if not args.Target:
            from tkinter import Tk, filedialog
            window = Tk()
            window.withdraw()
            args.Target = filedialog.askdirectory(title="选择已安装的灵犀目录，或新建一个空文件夹", mustexist=True)
            window.destroy()
            if not args.Target:
                return 0
        with ZipFile(Path(__file__).with_name("payload.zip")) as package:
            install(Path(args.Target).resolve(), package, args)
        return 0
    except Exception as exc:
        print("安装未完成", exc, file=sys.stderr, flush=True)
        return 1
    finally:
        if interactive and sys.stdin and sys.stdin.isatty():
            input("按回车关闭窗口…")


if __name__ == "__main__":
    sys.exit(main())

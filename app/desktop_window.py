"""灵犀桌面入口。启动与退出共用一把锁，窗口和服务各自只运行一份。"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import webbrowser
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/window-host"
PACKAGE = "microsoft.web.webview2"
VERSION = "1.0.2903.40"
SHA256 = "ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74"
LIBS = ["Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll"]
PID = ROOT / "run/server.pid"


def sdk() -> Path:
    """安装包自带控件。源码首次运行时从微软包源下载，核对固定摘要。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    package = ROOT / "app/webview.nupkg"
    if not package.exists():
        package = CACHE / "webview.nupkg"
    if not package.exists():
        url = f"https://api.nuget.org/v3-flatcontainer/{PACKAGE}/{VERSION}/{PACKAGE}.{VERSION}.nupkg"
        with urllib.request.urlopen(url, timeout=45) as response:
            data = response.read(32 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise ValueError("网页控件下载不完整，请检查网络。")
        temp = package.with_suffix(".part")
        temp.write_bytes(data)
        temp.replace(package)
    if hashlib.sha256(package.read_bytes()).hexdigest() != SHA256:
        raise ValueError("网页控件校验失败，请重新安装。")
    return package


def build() -> Path:
    src = ROOT / "app/LingxiWindow.cs"
    folder = CACHE / hashlib.sha256(src.read_bytes() + SHA256.encode()).hexdigest()[:16]
    exe = folder / "LingxiWindow.exe"
    if exe.exists() and all((folder / f).exists() for f in [*LIBS, "WebView2Loader.dll"]):
        return exe
    folder.mkdir(parents=True, exist_ok=True)
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with ZipFile(sdk()) as z:
        for lib in [*("lib/net462/" + name for name in LIBS), "runtimes/win-x64/native/WebView2Loader.dll"]:
            (folder / Path(lib).name).write_bytes(z.read(lib))
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
                    "/win32icon:" + str(ROOT / "app/static/logo.ico"), *("/r:" + lib for lib in LIBS),
                    "/out:" + exe.name, str(src)], cwd=folder, check=True)
    return exe


def request(port, path, pid=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET" if pid is None else "POST", path,
                     headers={"X-Lingxi-Pid": str(pid)} if pid else {})
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError("本机端口响应异常，请检查是否有其他程序占用。")
        return json.loads(resp.read())
    finally:
        conn.close()


def service(port):
    try:
        data = request(port, "/health")
    except (OSError, http.client.HTTPException):
        return None
    if (data.get("status") != "ok" or data.get("port") != port or not PID.exists()
            or str(data.get("pid")) != PID.read_text("ascii").strip()):
        raise ValueError("此端口的程序不属于当前目录，请检查灵犀的服务端口。")
    return data["pid"]


def shutdown(port):
    pid = service(port)
    if not pid:
        if PID.exists():
            raise RuntimeError("服务暂时没有响应。")
        return
    request(port, "/admin/shutdown", pid)
    for _ in range(150):
        if not PID.exists() and not service(port):
            return
        time.sleep(.2)
    raise RuntimeError("服务仍在退出，请稍后重试。")


def launch(cfg, page):
    if not service(cfg.port):
        if not (cfg.model_dir / "config.json").is_file():
            raise RuntimeError("缺少本地模型，请先运行 setup.bat。")
        subprocess.run(["wscript.exe", "//nologo", str(ROOT / "app/run_server_hidden.vbs")],
                       check=True, cwd=ROOT)
        for _ in range(300):
            if service(cfg.port):
                break
            time.sleep(.5)
        else:
            raise RuntimeError("服务启动超时，请查看 logs/server.log。")
    if page == "--show" or (cfg.open_browser and page == "search"):
        subprocess.Popen([str(build()), str(cfg.port)], cwd=ROOT)
    elif cfg.open_browser:
        webbrowser.open(f"http://127.0.0.1:{cfg.port}/" + ("docs" if page == "docs" else ""))


def main():
    import msvcrt
    sys.path.insert(0, str(ROOT))
    from app.config import Config
    cfg = Config()
    page = sys.argv[1].lower() if len(sys.argv) > 1 else "search"
    if page == "--sdk":
        print(sdk())
        return
    for folder in (cfg.run_dir, cfg.logs_dir, cfg.tmp_dir):
        folder.mkdir(parents=True, exist_ok=True)
    with (cfg.run_dir / "window-launch.lock").open("a+b") as lock:
        lock.seek(0)
        for _ in range(1200):
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(.2)
        else:
            raise RuntimeError("另一次启动尚未结束，请稍后重试。")
        if page == "--shutdown":
            shutdown(cfg.port)
        elif page == "--build":
            print(build())
        elif page == "--close":
            import ctypes
            key = hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:20]
            kernel = ctypes.WinDLL("kernel32")
            kernel.OpenEventW.restype = ctypes.c_void_p
            handle = kernel.OpenEventW(2, False, "Local\\LingxiClose" + key)
            if handle:
                kernel.SetEvent(ctypes.c_void_p(handle))
                kernel.CloseHandle(ctypes.c_void_p(handle))
        else:
            launch(cfg, page)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if os.environ.get("EG2_HIDDEN") == "1" and "--shutdown" not in sys.argv:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "灵犀启动失败", 16)
            sys.exit(2)
        raise

"""源码目录更新：按正式版之间的差异合并程序文件，不操作仓库、配置或资料。"""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile, ZIP_DEFLATED

SCRIPT = re.compile(r'app/static/app\.[a-f0-9]{12}\.js')
ENTRY = re.compile(rb'src="/static/(app\.[a-f0-9]{12}\.js)"')
PAGE = "app/static/search.html"
LIMIT = 64 * 1024 * 1024
# 只接收桌面窗口用到的启动文件，不放开任意批处理、运行目录或本地配置。
WINDOW_FILES = {"app/LingxiWindow.cs", "app/webview.nupkg", "run/restart_server.py",
                "启动灵犀.vbs", "start.bat", "stop.bat", "search.bat"}


class UpdateError(Exception):
    """可直接展示给用户的更新提示。"""


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def target(root, name):
    if name not in WINDOW_FILES and (not re.fullmatch(r"(?:app/(?:static/)?|run/ocr_bridges/)[\w.-]+\.(?:py|js|css|html|png|ico)|VERSION", name)
            or name.casefold() == "app/source_update.py"):
        raise UpdateError("新版涉及额外组件，请手动合并。没有覆盖本地代码。")
    path = root / name
    if path.resolve() != path or not path.resolve().is_relative_to(root) or path.is_symlink():
        raise UpdateError("程序文件存在外部链接，已停止更新。")
    return path


def payload(archive, version):
    with ZipFile(archive) as outer:
        names = outer.namelist()
        if "installer/payload.zip" in names:
            # 旧版对照包（setup.zip）里嵌着一层 payload.zip，继续兼容。
            inner = outer.getinfo("installer/payload.zip")
            if inner.file_size > LIMIT:
                raise UpdateError("安装包过大。")
            raw = outer.read(inner)
            source = ZipFile(BytesIO(raw))
        else:
            # 源码版专用更新包（lingxi-vX-source.zip）：文件直接平铺在压缩包根。
            source = outer
        with source as z:
            names = z.namelist()
            if (len(set(n.casefold() for n in names)) != len(names)
                    or sum(i.file_size for i in z.infolist()) > LIMIT):
                raise UpdateError("安装包内容异常。")
            files = {n: z.read(n) for n in names if not n.endswith("/")}
    if (files["VERSION"].strip().decode() != version
            or not re.search(rb'(?m)^VERSION = "' + re.escape(version.encode()) + rb'"\s*$', files["app/version.py"])):
        raise UpdateError("安装包与发布版本不符。")
    # 部分发布包改了脚本文件名，却沿用了旧页面里的引用。以包内唯一的同版脚本为准。
    scripts = [n for n in files if SCRIPT.fullmatch(n)]
    if len(scripts) != 1 or ("const EG2_VER = '" + version + "';").encode() not in files[scripts[0]]:
        raise UpdateError("无法确认新旧版本的界面脚本。")
    files["main.js"] = files.pop(scripts[0])
    return files


def normalized(data):
    return data.replace(b"\r\n", b"\n") if data is not None else None


def merge(name, local, base, newer):
    if normalized(local) == normalized(base) or local == newer:
        return newer
    if normalized(newer) == normalized(base):
        return local
    if None not in (local, base, newer) and name.endswith((".py", ".js", ".css", ".html")):
        with tempfile.TemporaryDirectory() as work:
            for file, value in zip(("local", "base", "new"), (local, base, newer)):
                (Path(work) / file).write_bytes(normalized(value))
            result = subprocess.run(
                [shutil.which("git"), "merge-file", "-p", "local", "base", "new"],
                cwd=work, capture_output=True, timeout=30)
            if result.returncode == 0:
                return result.stdout
    raise UpdateError(f"新版和你都改了 {name}，无法自动合并。原文件已保留。")


def plan(root, base, latest):
    changes = {}

    def add(name, data):
        path = target(root, name)
        before = path.read_bytes() if path.exists() else None
        if data != before:
            if data is None:
                raise UpdateError(f"缺少本地文件 {name}，请先检查。")
            if name.endswith(".py"):
                compile(data, name, "exec")
            changes[name] = (before, data)

    for name in sorted(set(base) | set(latest)):
        if name in (PAGE, "main.js", "VERSION", "README.md", "config.example.ini") or name.startswith("docs/"):
            continue
        old, new = base.get(name), latest.get(name)
        if old == new or (name.endswith((".py", ".js", ".css", ".html", ".txt")) and normalized(old) == normalized(new)):
            continue
        if new is None:
            raise UpdateError("新版移除了程序文件，需要手动合并。")
        # 源码目录可能已经手动装过同一份更新组件。只接受内容一致，绝不覆盖正在执行的脚本。
        if (name == "app/source_update.py" and (root / name).is_file()
                and (root / name).resolve() == root / name
                and normalized((root / name).read_bytes()) == normalized(new)):
            continue
        path = target(root, name)
        current = path.read_bytes() if path.exists() else None
        add(name, merge(name, current, old, new))

    page = target(root, PAGE).read_bytes()
    def entry(data):
        if len(ENTRY.findall(data)) != 1:
            raise UpdateError("没有找到唯一的主界面脚本。")
        return ENTRY.sub(b'src="/static/app.primary.js"', data)

    html = merge(PAGE, entry(page), entry(base[PAGE]), entry(latest[PAGE]))
    active = "app/static/" + ENTRY.search(page)[1].decode()
    current_script = target(root, active).read_bytes()
    script = merge(active, current_script, base["main.js"], latest["main.js"])
    new_name = "app/static/app." + digest(script)[:12] + ".js"
    if target(root, new_name).exists() and (root / new_name).read_bytes() != script:
        raise UpdateError("新脚本与本地文件重名，未覆盖原文件。")
    add(new_name, script)
    add(PAGE, html.replace(b'src="/static/app.primary.js"', b'src="/static/' + Path(new_name).name.encode() + b'"'))
    # 旧脚本保留原名。停服前后都复核，避免把用户刚保存的改动留在旧脚本里。
    if active != new_name:
        changes[active] = (current_script, current_script)
    if (root / "VERSION").exists():
        add("VERSION", merge("VERSION", (root / "VERSION").read_bytes(), base["VERSION"], latest["VERSION"]))
    return changes


def launch(root, port, old, new, baseline, package, busy):
    changes = plan(root, payload(baseline, old), payload(package, new))
    if "app/version.py" not in changes:
        raise UpdateError("本机版本已经变化，请刷新页面。")
    if busy():
        raise UpdateError("有新的扫描或问答任务，请等任务结束后再更新。")
    with tempfile.NamedTemporaryFile(prefix="lingxi-plan-", suffix=".zip", delete=False) as file:
        job = Path(file.name)
        with ZipFile(file, "w", ZIP_DEFLATED) as z:
            z.writestr("before.json", json.dumps({k: digest(v[0]) for k, v in changes.items()}))
            for name, (_, data) in changes.items():
                z.writestr(name, data)
    try:
        # 独立进程等旧服务完全退出后再写入文件，避免同一进程混用两个版本。
        return subprocess.Popen([sys.executable, "-I", str(root / "app/source_update.py"),
                                 str(job), digest(job.read_bytes()), str(port), old, new],
                                cwd=root, creationflags=subprocess.CREATE_NEW_CONSOLE)
    except Exception:
        job.unlink(missing_ok=True)
        raise


def apply(root, changes, port, old, new, launcher):
    backup = root / "backups"
    backup.mkdir(exist_ok=True)
    if backup.resolve() != backup:
        raise UpdateError("备份目录存在外部链接。")
    archive = backup / f"source-v{old}-{time.time_ns()}.zip"
    previous = {}
    def check(name):
        path = target(root, name)
        data = path.read_bytes() if path.exists() else None
        if digest(data) != changes[name][0]:
            raise UpdateError(f"{name} 在检查后又有改动，已取消更新。")
        return data

    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        for name in changes:
            previous[name] = check(name)
            if previous[name] is not None:
                z.writestr(name, previous[name])
    with ZipFile(archive) as z:
        if z.testzip():
            raise UpdateError("程序备份校验失败。")
    print("旧程序已备份到", archive, flush=True)
    if not launcher.stop_service(root, port, old):
        raise UpdateError("原服务已停止，取消本次更新。")
    written = []
    try:
        for name, (_, data) in changes.items():
            check(name)
            if data == previous[name]:
                continue
            launcher.write_file(target(root, name), data)
            written.append(name)
        launcher.restart(root, port, new)
    except Exception:
        # 只恢复本次已写入且之后没有被编辑过的文件。
        if launcher.health(port) is not None:
            launcher.stop_service(root, port, new)
        for name in reversed(written):
            path = target(root, name)
            if path.read_bytes() != changes[name][1]:
                continue
            if previous[name] is None:
                path.unlink()
            else:
                launcher.write_file(path, previous[name])
        launcher.restart(root, port, old)
        raise


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from installer import launcher
    job, expected, port, old, new = sys.argv[1:]
    raw = Path(job).read_bytes()
    if digest(raw) != expected:
        raise UpdateError("更新任务校验失败。")
    Path(job).unlink()
    with ZipFile(BytesIO(raw)) as z:
        changes = {n: (h, z.read(n)) for n, h in json.loads(z.read("before.json")).items()}
    apply(root, changes, int(port), old, new, launcher)


if __name__ == "__main__":
    main()

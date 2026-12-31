"""只检查原仓库的正式版。下载地址和安装目录都由服务端决定。"""
from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request as Download, build_opener

from fastapi import APIRouter, HTTPException, Request

from . import source_update
from .auth import Auth, COOKIE_NAME, CSRF_HEADER
from .config import Config
from .version import VERSION

ROOT = Path(__file__).resolve().parents[1]
REPO = "yqdnsjs-qq/lingxi"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MAX_SIZE = 256 * 1024 * 1024


class _Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if req.full_url.startswith("https://api.github.com/") or target.scheme != "https" or target.netloc not in {
            "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"
        }:
            raise ValueError("安装包跳转地址异常")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    req = Download(url, headers={"User-Agent": "Lingxi-Updater/" + VERSION})
    return build_opener(_Redirects()).open(req, timeout=20)


def _version(tag: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"v?[0-9]{1,6}\.[0-9]{1,6}(?:\.[0-9]{1,6})?", tag):
        raise ValueError("无法识别版本号")
    parts = tag.lstrip("v").split(".")
    return int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) == 3 else 0


def _parse(data: dict) -> dict:
    tag = data["tag_name"]
    if data["draft"] or data["prerelease"]:
        raise ValueError("不是正式版")
    newer = _version(tag) > _version(VERSION)
    def asset(suffix):
        name = f"lingxi-{tag}-setup.{suffix}"
        url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
        for item in data.get("assets", []):
            digest = item.get("digest") or ""
            if (item.get("name") == name and item.get("browser_download_url") == url
                    and item.get("state") == "uploaded" and 0 < item["size"] <= MAX_SIZE
                    and re.fullmatch("sha256:[a-f0-9]{64}", digest)):
                return url, item["size"], digest[7:]
        return None

    result = dict(latest=tag.lstrip("v"), available=newer, checked=int(time.time()),
                  asset=asset("exe"), source=asset("zip"))
    return result


def _latest() -> dict:
    with _open(LATEST) as response:
        return _parse(json.loads(response.read(2 * 1024 * 1024)))


def _download(asset, dest):
    url, size, digest = asset
    checksum = hashlib.sha256()
    deadline = time.monotonic() + 300
    with _open(url) as response, dest.open("xb") as file:
        while chunk := response.read(256 * 1024):
            if time.monotonic() > deadline:
                raise TimeoutError("下载超时")
            if file.tell() + len(chunk) > size:
                raise ValueError("安装包过大")
            checksum.update(chunk)
            file.write(chunk)
        if file.tell() != size or checksum.hexdigest() != digest:
            raise ValueError("安装包校验失败")


def _baseline(folder):
    # 首次升级优先用本机已核验的发布包。以后按当前版本从原仓库找对应的基准包。
    if VERSION == "4.1.0":
        local = ROOT / "release/4.1.0/verified/lingxi-v4.1.0-setup.zip"
        if (local.is_file() and local.stat().st_size < MAX_SIZE
                and hashlib.sha256(local.read_bytes()).hexdigest() ==
                "07816daab01adfa70c011a19537b415873265c986f6f6a07fd9fd247aef25d70"):
            return local
    with _open(f"https://api.github.com/repos/{REPO}/releases/tags/v{VERSION}") as response:
        info = _parse(json.loads(response.read(2 * 1024 * 1024)))
    if info["latest"] != VERSION or not info["source"]:
        raise source_update.UpdateError("找不到当前版本的对照包，无法安全合并。")
    path = folder / "base.zip"
    _download(info["source"], path)
    return path


def _launch_source(info, port, busy):
    with tempfile.TemporaryDirectory(prefix="lingxi-compare-") as work:
        folder = Path(work)
        package = folder / "update.zip"
        _download(info["source"], package)
        return source_update.launch(ROOT, port, VERSION, info["latest"], _baseline(folder), package, busy)


def _launch(asset: tuple, busy) -> None:
    folder = Path(tempfile.mkdtemp(prefix="lingxi-update-"))
    exe = folder / "setup.exe"
    try:
        _download(asset, exe)
        if busy():
            raise HTTPException(409, "有新的扫描或问答任务，请等任务结束后再更新。")
        # 安装程序自行备份、停服和重启。独立窗口便于查看安装结果。
        subprocess.Popen([str(exe), "-Target", str(ROOT)], cwd=folder,
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _source_tree() -> bool:
    # 从仓库下载的源码压缩包不含 .git，但有完整的打包脚本。
    return (ROOT / ".git").exists() or (
        (ROOT / "installer/build.py").is_file() and (ROOT / "installer/launcher.py").is_file())


def _desktop() -> bool:
    return os.name == "nt" and ((ROOT / "run/deploy/sync_db.py").is_file()
                               or (_source_tree() and (ROOT / "start.bat").is_file()))


def _local_admin(request: Request, admin: bool) -> str:
    if not admin:
        return "请让管理员在安装灵犀的电脑上更新。"
    if not request.client or request.client.host not in ("127.0.0.1", "::1") or (
        request.url.hostname not in ("127.0.0.1", "::1", "localhost")
    ) or any(h in request.headers for h in ("forwarded", "x-forwarded-for", "x-forwarded-host")):
        return "请在安装灵犀的电脑上用本机地址打开此页。"
    if not _desktop():
        return "服务器请按部署手册更新。"
    return ""


def _restriction(request: Request, admin: bool) -> str:
    reason = _local_admin(request, admin)
    if reason:
        return reason
    if _source_tree():
        if not (ROOT / "installer/launcher.py").is_file() or not (ROOT / "app/source_update.py").is_file():
            return "源码更新组件不完整，无法安全合并。"
        if not shutil.which("git"):
            return "请先安装 Git 并重启灵犀，以便合并本地改动。"
    if (not (ROOT / "start.bat").is_file() or not (ROOT / "venv/Scripts/python.exe").is_file()
            or re.search(r'[&|<>^%!"()]', str(ROOT))):
        return "当前安装目录不支持自动更新，请从发布页下载安装程序。"
    return ""


def create_router(cfg: Config) -> APIRouter:
    auth = Auth(cfg.db_path)
    lock = threading.Lock()
    cached = None
    last_attempt = float("-inf")
    installing = False
    process = None
    session = secrets.token_hex(12)
    disabled = ROOT / "run/update-auto.off"
    wake = threading.Event()
    stopped = threading.Event()
    desktop = _desktop()

    def lookup(force: bool):
        nonlocal cached, last_attempt
        with lock:
            age = time.monotonic() - last_attempt
            if age >= (20 if force else 21600 if cached else 300):
                last_attempt = time.monotonic()
                cached = None
                try:
                    cached = _latest()
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    pass
            if not cached:
                raise HTTPException(503, "暂时连不上 GitHub 或无法确认正式版信息，请稍后重试。")
            return cached

    def monitor():
        # 窗口尚未打开时也检查。与界面共用缓存和锁，避免同时请求发布页。
        while not stopped.is_set():
            wake.clear()
            interval = None
            if not disabled.exists():
                try:
                    info = lookup(False)
                    logging.getLogger("eg2.updates").info("自动检查完成，最新正式版 v%s", info["latest"])
                except HTTPException:
                    logging.getLogger("eg2.updates").info("暂时无法检查正式版，稍后重试")
                interval = max(1, last_attempt + (21600 if cached else 300) - time.monotonic())
            if not stopped.is_set():
                wake.wait(interval)

    @asynccontextmanager
    async def lifespan(app):
        if desktop:
            threading.Thread(target=monitor, name="lingxi-updates", daemon=True).start()
        try:
            yield
        finally:
            stopped.set()
            wake.set()

    router = APIRouter(prefix="/api/updates", lifespan=lifespan)

    @router.get("/preferences")
    def preferences(request: Request):
        user = auth.who(request.cookies.get(COOKIE_NAME))
        local = not _local_admin(request, bool(user and user["role"] == "admin"))
        info = cached
        return dict(manage=local, enabled=not disabled.exists() if local else None,
                    session=session, checked=info["checked"] if info else None)

    def authorized(request):
        user = auth.who(request.cookies.get(COOKIE_NAME))
        if (not user or user["role"] != "admin"
                or not Auth.check_csrf(user, request.headers.get(CSRF_HEADER))
                or request.headers.get("origin") != str(request.base_url).rstrip("/")):
            raise HTTPException(403, "请在本机用管理员账号登录后重试。")

    @router.post("/preferences")
    def set_preferences(request: Request, enabled: bool):
        authorized(request)
        reason = _local_admin(request, True)
        if reason:
            raise HTTPException(403, reason)
        if enabled:
            disabled.unlink(missing_ok=True)
        else:
            disabled.touch()
        wake.set()
        return dict(enabled=enabled)

    def running():
        nonlocal installing, process
        if process is not None and process.poll() is not None:
            process = None
            installing = False
        return installing

    @router.get("/check")
    def check(request: Request, force: bool = False):
        user = auth.who(request.cookies.get(COOKIE_NAME))
        info = lookup(force)
        reason = _restriction(request, bool(user and user["role"] == "admin"))
        source = _source_tree()
        if not reason and not info["source" if source else "asset"]:
            reason = "发布页缺少可校验的安装包，请查看发布说明。"
        with lock:
            return dict(current=VERSION, latest=info["latest"], available=info["available"],
                        checked=info["checked"], reason=reason, source=source, installing=running(),
                        session=session)

    @router.post("/install")
    def install(request: Request, version: str):
        nonlocal installing, process
        authorized(request)
        reason = _restriction(request, True)
        if reason:
            raise HTTPException(403, reason)
        info = lookup(True)
        source = _source_tree()
        if not info["available"] or info["latest"] != version or not info["source" if source else "asset"]:
            raise HTTPException(409, "发布信息有变化，请重新检查更新。")

        def busy():
            state = request.app.state
            indexer = getattr(state, "indexer", None)
            return getattr(state, "kb_busy", 0) or (indexer and indexer.status().get("running"))

        with lock:
            if running() or busy():
                raise HTTPException(409, "灵犀正在更新、扫描或回答问题，请稍后再试。")
            installing = True
        try:
            if source:
                process = _launch_source(info, cfg.port, busy)
            else:
                _launch(info["asset"], busy)
        except Exception as exc:
            with lock:
                installing = False
            if isinstance(exc, HTTPException):
                raise
            if isinstance(exc, source_update.UpdateError):
                raise HTTPException(409, str(exc)) from exc
            raise HTTPException(502, "下载、校验或启动安装程序失败。请检查网络和磁盘空间后重试。")
        return {"ok": True}

    return router

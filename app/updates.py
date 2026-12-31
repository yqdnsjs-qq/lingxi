"""只检查原仓库的正式版。下载地址和安装目录都由服务端决定。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request as Download, build_opener

from fastapi import APIRouter, HTTPException, Request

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
        if req.full_url == LATEST or target.scheme != "https" or target.netloc not in {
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
    result = dict(latest=tag.lstrip("v"), available=newer, checked=int(time.time()), asset=None)
    name = f"lingxi-{tag}-setup.exe"
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    for item in data.get("assets", []):
        digest = item.get("digest") or ""
        if (item.get("name") == name and item.get("browser_download_url") == url
                and item.get("state") == "uploaded" and 0 < item["size"] <= MAX_SIZE
                and re.fullmatch("sha256:[a-f0-9]{64}", digest)):
            result["asset"] = (url, item["size"], digest[7:])
            break
    return result


def _latest() -> dict:
    with _open(LATEST) as response:
        return _parse(json.loads(response.read(2 * 1024 * 1024)))


def _launch(asset: tuple, busy) -> None:
    url, size, digest = asset
    folder = Path(tempfile.mkdtemp(prefix="lingxi-update-"))
    exe = folder / "setup.exe"
    try:
        checksum = hashlib.sha256()
        deadline = time.monotonic() + 300
        with _open(url) as response, exe.open("xb") as file:
            while chunk := response.read(256 * 1024):
                if time.monotonic() > deadline:
                    raise TimeoutError("下载超时")
                if file.tell() + len(chunk) > size:
                    raise ValueError("安装包过大")
                checksum.update(chunk)
                file.write(chunk)
            if file.tell() != size or checksum.hexdigest() != digest:
                raise ValueError("安装包校验失败")
        if busy():
            raise HTTPException(409, "有新的扫描或问答任务，请等任务结束后再更新。")
        # 安装程序自行备份、停服和重启。独立窗口便于查看安装结果。
        subprocess.Popen([str(exe), "-Target", str(ROOT)], cwd=folder,
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _restriction(request: Request, admin: bool) -> str:
    if not admin:
        return "请让管理员在安装灵犀的电脑上更新。"
    if not request.client or request.client.host not in ("127.0.0.1", "::1") or (
        request.url.hostname not in ("127.0.0.1", "::1", "localhost")
    ) or any(h in request.headers for h in ("forwarded", "x-forwarded-for", "x-forwarded-host")):
        return "请在安装灵犀的电脑上用本机地址打开此页。"
    if os.name != "nt" or not (ROOT / "run/deploy/sync_db.py").is_file():
        return "服务器请按部署手册更新。"
    if (ROOT / ".git").exists():
        return "当前运行的是源码版。为保留本地改动，请通过仓库更新代码。"
    if (not (ROOT / "start.bat").is_file() or not (ROOT / "venv/Scripts/python.exe").is_file()
            or re.search(r'[&|<>^%!"()]', str(ROOT))):
        return "当前安装目录不支持自动更新，请从发布页下载安装程序。"
    return ""


def create_router(cfg: Config) -> APIRouter:
    router = APIRouter(prefix="/api/updates")
    auth = Auth(cfg.db_path)
    lock = threading.Lock()
    cached = None
    last_attempt = -3600.0
    installing = False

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

    @router.get("/check")
    def check(request: Request, force: bool = False):
        user = auth.who(request.cookies.get(COOKIE_NAME))
        info = lookup(force)
        reason = _restriction(request, bool(user and user["role"] == "admin"))
        if not info["asset"]:
            reason = "发布页缺少可校验的安装程序，请查看发布说明。"
        return dict(current=VERSION, latest=info["latest"], available=info["available"],
                    checked=info["checked"], reason=reason, installing=installing)

    @router.post("/install")
    def install(request: Request, version: str):
        nonlocal installing
        user = auth.who(request.cookies.get(COOKIE_NAME))
        if (not user or user["role"] != "admin"
                or not Auth.check_csrf(user, request.headers.get(CSRF_HEADER))
                or request.headers.get("origin") != str(request.base_url).rstrip("/")):
            raise HTTPException(403, "请在本机用管理员账号登录后重试。")
        reason = _restriction(request, True)
        if reason:
            raise HTTPException(403, reason)
        info = lookup(True)
        if not info["available"] or info["latest"] != version or not info["asset"]:
            raise HTTPException(409, "发布信息有变化，请重新检查更新。")

        def busy():
            state = request.app.state
            indexer = getattr(state, "indexer", None)
            return getattr(state, "kb_busy", 0) or (indexer and indexer.status().get("running"))

        with lock:
            if installing or busy():
                raise HTTPException(409, "灵犀正在更新、扫描或回答问题，请稍后再试。")
            installing = True
        try:
            _launch(info["asset"], busy)
        except Exception as exc:
            with lock:
                installing = False
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(502, "下载、校验或启动安装程序失败。请检查网络和磁盘空间后重试。")
        return {"ok": True}

    return router

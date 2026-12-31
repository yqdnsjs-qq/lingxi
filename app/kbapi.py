"""知识库管理接口（4.0）。

一个知识库 = `data/index/kb/<slug>.db` 一个文件，删库/重建都不碰别的库。
权限：`kb_acl` 有记录 → 只放名单里的人；没记录 → 全员可读（默认不锁死）。
"""

from __future__ import annotations

import gc
import logging
import os
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel

log = logging.getLogger("eg2.kbapi")


class KbNew(BaseModel):
    slug: str
    title: str = ""
    dim: int = 768


class KbRename(BaseModel):
    title: str


class FolderIn(BaseModel):
    folder_id: int


class AclIn(BaseModel):
    users: list[dict] = []


def register(router: APIRouter, cfg, store, engine, local_open=None) -> None:  # noqa: ANN001
    from .kb import KbHub, disk_usage, stats_of

    _HUBS: dict = {}

    def hub() -> KbHub:
        # ★ 每次请求都 new 一个 KbHub 会让分库连接散落（删库时报 WinError 32 文件占用）✗
        key = (str(cfg.db_path), id(store))
        h = _HUBS.get(key)
        if h is None:
            h = _HUBS[key] = KbHub(cfg, store)
        return h

    def _who(request: Request):
        try:
            from .auth import COOKIE_NAME, Auth

            return Auth(cfg.db_path).who(request.cookies.get(COOKIE_NAME))
        except Exception:                                        # noqa: BLE001
            return None

    def _need_admin(request: Request) -> None:
        """能改知识库的人：本机放行 / 没启用登录 / 还没建账号 / 管理员。

        没启用账号体系时（users 表空）整台机器就是一个人在用，
        这时候还要求「管理员」等于把功能锁死（实测踩过）✓
        开发副本（EG2_ENFORCE_LOGIN=0）从本机 loopback 来的请求也算主人 ✓
        """
        if local_open is not None and local_open(cfg.local_strict):
            return
        auth_on = str(os.environ.get("EG2_ENFORCE_LOGIN", "0")).lower() in ("1", "yes", "true", "on")
        host = (request.client.host if request.client else "") or ""
        if not auth_on and host in ("127.0.0.1", "::1", "localhost"):
            return
        try:
            n = store._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]  # noqa: SLF001
        except Exception:                                        # noqa: BLE001
            n = 1
        if not n:
            return
        who = _who(request)
        if not who or who.get("role") != "admin":
            raise HTTPException(status_code=403, detail="只有管理员能改知识库")

    def _row(h, slug: str) -> dict:                               # noqa: ANN001
        kb = h.get(slug)
        if not kb:
            raise HTTPException(status_code=404, detail="没有这个知识库：%s" % slug)
        return kb

    _LIST_CACHE: dict = {"t": 0.0, "body": None}

    def _drop_list_cache() -> None:
        _LIST_CACHE["t"] = 0.0
        _LIST_CACHE["body"] = None

    @router.get("/api/kb")
    def kb_list(request: Request):
        """知识库列表。★ 8 秒缓存：describe 要挨个打开分库，4 个库约 3 秒，界面 45 秒一刷就够用 ✓"""
        import time as _t                                   # noqa: PLC0415

        h = hub()
        who = _who(request)
        uid = int((who or {}).get("id") or 0)
        _h0 = (request.client.host if request.client else "") or ""
        allowed = set(h.allowed_slugs(uid if uid else None,
                                      local=_h0 in ("127.0.0.1", "::1", "localhost")))
        _ck = (uid, tuple(sorted(str(s) for s in (allowed or []) if s)))   # 过滤 None 再排序，否则 str 和 None 比大小直接 500 ✗
        _now = _t.time()
        if (_LIST_CACHE["body"] and _LIST_CACHE.get("key") == _ck
                and _now - _LIST_CACHE["t"] < 8.0):
            return _LIST_CACHE["body"]
        out = []
        for kb in h.rows():
            item = h.describe(kb["slug"])
            item["allowed"] = kb["slug"] in allowed
            out.append(item)
        body = {"count": len(out), "kbs": out}
        _LIST_CACHE.update({"t": _now, "body": body, "key": _ck})
        return body

    @router.post("/api/kb")
    def kb_create(request: Request, body: KbNew):
        _need_admin(request)
        _drop_list_cache()
        h = hub()
        try:
            kb = h.create(body.slug, body.title or body.slug, dim=body.dim)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "kb": h.describe(kb["slug"])}

    @router.put("/api/kb/{slug}")
    def kb_rename(slug: str, request: Request, body: KbRename):
        _need_admin(request)
        _drop_list_cache()
        h = hub()
        _row(h, slug)
        h.rename(slug, body.title.strip())
        return {"ok": True, "kb": h.describe(slug)}

    @router.delete("/api/kb/{slug}")
    def kb_delete(slug: str, request: Request):
        _need_admin(request)
        _drop_list_cache()
        h = hub()
        _row(h, slug)
        h.close(slug)
        gc.collect()                                 # 先把可能残留的连接交给 GC 收掉 ✓
        last = None
        for _ in range(5):                           # Windows 上文件句柄释放有延迟，重试几次
            try:
                h.delete(slug)
                return {"ok": True, "deleted": slug}
            except PermissionError as exc:
                last = exc
                time.sleep(0.3)
                gc.collect()
        raise HTTPException(status_code=409, detail="删不掉（文件还被占用）：%s" % last)

    @router.get("/api/kb/{slug}")
    def kb_detail(slug: str, request: Request):
        h = hub()
        _row(h, slug)
        item = h.describe(slug)
        assigned = {int(r["folder_id"]): r for r in h.folders_of(slug)}
        inside = {int(f["id"]) for f in h.open(slug).list_folders(stats=False, check_exists=False)}
        folders = []
        for f in store.list_folders(stats=False, check_exists=False):
            fid = int(f["id"])
            pair = assigned.get(fid) or {}
            kb_fid = pair.get("kb_folder_id")
            folders.append({
                "id": fid,
                "path": f.get("path"),
                "in_kb": fid in assigned,
                "kb_folder_id": kb_fid,
                # 分库里的 id 才是「已索引」的判据（主库 id 与分库 id 不是一回事）
                "indexed": bool(kb_fid is not None and int(kb_fid) in inside),
            })
        item["folders"] = folders
        item["acl"] = h.acl_list(slug)
        return item

    @router.post("/api/kb/{slug}/folders")
    def kb_assign(slug: str, request: Request, body: FolderIn):
        _need_admin(request)
        _drop_list_cache()
        h = hub()
        _row(h, slug)
        ok = h.assign_folder(int(body.folder_id), slug)
        if not ok:
            raise HTTPException(status_code=400, detail="这个文件夹挂不进去（可能已属于别的库）")
        return {"ok": True, "kb": h.describe(slug)}

    @router.delete("/api/kb/{slug}/folders/{fid}")
    def kb_unassign(slug: str, request: Request, fid: int):
        _need_admin(request)
        _drop_list_cache()
        h = hub()
        _row(h, slug)
        h.unassign_folder(int(fid))
        return {"ok": True, "kb": h.describe(slug)}

    @router.put("/api/kb/{slug}/acl")
    def kb_acl_set(slug: str, request: Request, body: AclIn):
        _need_admin(request)
        _drop_list_cache()
        h = hub()
        _row(h, slug)
        for u in body.users:
            try:
                h.acl_set(slug, int(u.get("user_id") or 0), str(u.get("perm") or "read"))
            except (TypeError, ValueError):
                continue
        return {"ok": True, "acl": h.acl_list(slug)}

    @router.get("/api/kb/{slug}/policy")
    def kb_policy_get(slug: str, request: Request):
        _need_admin(request)
        from app import kbpolicy as _kbp                    # noqa: PLC0415

        h = hub()
        _row(h, slug)
        return {"ok": True, "policy": _kbp.policy_of(cfg, store, slug)}

    @router.put("/api/kb/{slug}/policy")
    def kb_policy_put(slug: str, request: Request, body: dict = Body(...)):
        """设置隐私策略：offline=true 即「不联网」，内容不出本机。★ 同步函数：跑在线程池，别堵事件循环"""
        _need_admin(request)
        _drop_list_cache()
        from app import kbpolicy as _kbp                    # noqa: PLC0415

        raw = body.get("policy") if isinstance(body, dict) and "policy" in body else body
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="policy 要是一个对象")
        pol = _kbp.normalize(raw)
        h = hub()
        _row(h, slug)
        h.set_policy(slug, pol)
        if pol.get("offline"):
            # 隐私库默认只放「当前这个人」：ACL 空 = 所有人可读，这里补一条本人 ✓
            if not h.acl_list(slug):
                me = _who(request) or {}
                uid = int(me.get("id") or 0)
                if not uid:
                    # 本机开发模式没有 cookie：退而取第一个管理员，别退化成「所有人可读」✓
                    try:
                        row = store._conn.execute(                       # noqa: SLF001
                            "SELECT id FROM users ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END, id LIMIT 1"
                        ).fetchone()
                        uid = int(row[0]) if row else 0
                    except Exception:                                    # noqa: BLE001
                        uid = 0
                if uid:
                    h.acl_set(slug, uid, "read")
                    _kbp.audit(slug, "acl", "自动收紧为仅本人可读（user_id=%s）" % uid)
            h.close(slug)                                    # 关掉缓存连接，下次按新策略重开
        _kbp.audit(slug, "policy", "策略更新：%s" % pol)
        return {"ok": True, "policy": pol}

    _IDX: dict = {}

    @router.post("/api/kb/{slug}/index")
    def kb_index(slug: str, request: Request, force: bool = Query(False)):
        """把挂在某个库下的文件夹索引进这个库（后台线程，不另起进程抢显存）。"""
        _need_admin(request)
        h = hub()
        _row(h, slug)
        job = _IDX.get(slug) or {}
        idx = job.get("indexer")
        if idx is not None and idx.is_running():
            raise HTTPException(status_code=409, detail="这个库正在索引，等它跑完")
        if engine.model is None:
            raise HTTPException(status_code=503, detail="模型还没加载完，请稍候")
        fids = [int(f["kb_folder_id"]) for f in h.folders_of(slug)]
        if not fids:
            raise HTTPException(status_code=400, detail="这个库还没挂文件夹（先勾上文件夹）")
        from .indexer import Indexer

        st = h.open(slug)
        idx = Indexer(cfg, st, engine)
        _IDX[slug] = {"indexer": idx, "started": time.time(), "folders": fids}

        def work() -> None:
            try:
                idx.start(fids, force=bool(force))
            except Exception as exc:                             # noqa: BLE001
                log.warning("知识库 %s 索引起不来：%s", slug, exc)

        threading.Thread(target=work, name="kb-index-%s" % slug, daemon=True).start()
        return {"ok": True, "started": True, "folders": fids}

    @router.get("/api/kb/{slug}/index")
    def kb_index_status(slug: str):
        job = _IDX.get(slug) or {}
        idx = job.get("indexer")
        if idx is None:
            return {"kb": slug, "running": False, "state": "idle"}
        s = dict(idx.status())
        s["kb"] = slug
        s["running"] = idx.is_running()
        return s

    @router.get("/api/kb/stats/all")
    def kb_stats(request: Request):
        """每个库占多少磁盘（建库/清理时看体积用）。"""
        h = hub()
        out = []
        for kb in h.rows():
            path = h.path_of(kb["slug"])
            out.append({"slug": kb["slug"], "title": kb["title"],
                        "file": str(path), "bytes": disk_usage(path)})
        return {"kbs": out, "total": sum(x["bytes"] for x in out)}

    _ = (stats_of, engine)                                        # 保留给后续统计用

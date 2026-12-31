"""4.0：文件夹 → 知识库的自动路由。

主库扫完一个文件夹时，如果这个文件夹归某个知识库，就把**同一个文件夹**
在分库里再索引一遍（分库有自己的 folders 行和 file 行，互不干扰）。
一个库同一时间只跑一个同步任务；钩子里的异常一律吞掉，绝不影响主扫描。
"""

from __future__ import annotations

import logging
import threading

log = logging.getLogger("eg2.kbauto")

_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def status() -> dict:
    with _LOCK:
        return {slug: {"running": bool(j["indexer"].is_running()),
                       "started": j["started"]}
                for slug, j in _JOBS.items()}


def sync_folder(runtime, folder_id: int) -> dict:
    """把主库的某个文件夹同步到它所属的知识库。runtime 需要 cfg/store/engine。"""
    from .indexer import Indexer                       # noqa: PLC0415
    from .kb import KbHub                              # noqa: PLC0415

    hub = KbHub(runtime.cfg, runtime.store)
    pair = hub.kb_of_folder(int(folder_id))
    if not pair:
        return {"synced": False, "reason": "这个文件夹没归任何知识库"}

    slug = pair["slug"]
    kb_fid = None
    for row in hub.folders_of(slug):
        if int(row["folder_id"]) == int(folder_id):
            kb_fid = int(row["kb_folder_id"])
            break
    if kb_fid is None:
        return {"synced": False, "reason": "知识库里没有对应的文件夹行"}

    with _LOCK:
        job = _JOBS.get(slug)
        if job is not None and job["indexer"].is_running():
            return {"synced": False, "reason": "这个库正在同步，稍后再说", "slug": slug}
        store = hub.open(slug)
        indexer = Indexer(runtime.cfg, store, runtime.engine)
        _JOBS[slug] = {"indexer": indexer, "started": __import__("time").time(),
                       "folder_id": int(folder_id)}

    def work() -> None:
        try:
            indexer.start([kb_fid], force=False)
        except Exception as exc:                              # noqa: BLE001
            log.warning("知识库 %s 自动同步失败：%s", slug, exc)

    threading.Thread(target=work, name="kb-auto-%s" % slug, daemon=True).start()
    log.info("文件夹 %s 归知识库 %s，已开始自动同步（kb_folder=%s）",
             folder_id, slug, kb_fid)
    return {"synced": True, "slug": slug, "kb_folder_id": kb_fid}


def make_hook(runtime):                                     # noqa: ANN001, ANN201
    """给 Indexer.on_folder_done 用的回调（带异常兜底）。"""
    def hook(folder_id: int) -> None:
        try:
            sync_folder(runtime, folder_id)
        except Exception as exc:                              # noqa: BLE001
            log.warning("文件夹 %s 自动同步知识库失败：%s", folder_id, exc)

    return hook

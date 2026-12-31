"""知识库分库（4.0）：每个「知识库分类」一个独立 SQLite 文件。

为什么这么做（项目主 2026-11-19 定的）：
  · 现在 62 万文件、2.9 GB 全挤在一个 index.db 里，重建/新增一个分类要动整库；
  · 变成「一个分类一个库文件」以后：重建只删自己那个文件，别的分类不受影响；
    没授权的库进程根本不会打开（省内存、省算力，而且权限是硬隔离）。

结构：
  data\\index\\index.db      主库：文件夹、用户、会话、ACL、知识库注册表、全盘文件名
  data\\index\\kb\\<slug>.db 分库：该分类自己的 files / chunks / 向量 / FTS

分库用的是**同一套 schema**（Store(cfg, path) 自己会建表），所以索引、检索、
FTS、向量矩阵全部沿用现有代码，不需要另写一套读写逻辑。
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import time
from pathlib import Path

log = logging.getLogger(__name__)

#: 默认建的 4 个分类（项目主 2026-11-19 指定；后面可自由增减）
DEFAULT_KBS: list[tuple[str, str]] = [
    ("design", "设计类"),
    ("classic", "古典知识"),
    ("print", "印前"),
    ("ai", "AI"),
]

REGISTRY_SCHEMA = """
CREATE TABLE IF NOT EXISTS kbs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    slug        TEXT UNIQUE NOT NULL,   -- 英文短名，也是库文件名
    title       TEXT NOT NULL,          -- 中文显示名
    file        TEXT NOT NULL,          -- 相对 data/index/kb 的文件名
    dim         INTEGER NOT NULL DEFAULT 768,
    note        TEXT DEFAULT '',
    state       TEXT DEFAULT 'ready',   -- ready / building / error
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS folder_kb (
    folder_id    INTEGER PRIMARY KEY,   -- 主库 folders.id
    kb_id        INTEGER NOT NULL,
    kb_folder_id INTEGER NOT NULL,      -- 分库里的 folders.id
    added_at     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_acl (
    kb_id   INTEGER NOT NULL,
    user_id INTEGER NOT NULL,           -- 0 = 所有人
    perm    TEXT NOT NULL DEFAULT 'read',
    PRIMARY KEY (kb_id, user_id)
);
"""


class KbHub:
    """知识库注册表 + 分库文件管理（线程内使用；不缓存跨线程连接）。"""

    def __init__(self, cfg, store=None):
        from .store import Store                      # noqa: PLC0415

        self.cfg = cfg
        self.store = store or Store(cfg)
        self._stores: dict[str, object] = {}
        with self.store._lock:                        # noqa: SLF001 — 同一把锁，避免并发建表
            self.store._conn.executescript(REGISTRY_SCHEMA)
            # 4.0 隐私策略列（老库靠这条 ALTER 补齐，重复执行无副作用）✓
            cols = {r[1] for r in self.store._conn.execute("PRAGMA table_info(kbs)")}
            if "policy" not in cols:
                self.store._conn.execute("ALTER TABLE kbs ADD COLUMN policy TEXT DEFAULT ''")
            self.store._conn.commit()

    # ---------- 路径 ----------
    @property
    def kb_dir(self) -> Path:
        d = Path(self.cfg.db_path).parent / "kb"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def path_of(self, slug: str) -> Path:
        return self.kb_dir / ("%s.db" % slug)

    # ---------- 注册表 ----------
    def rows(self) -> list[dict]:
        # ★ 2026-11-20：不能再直接拿 store._conn 执行——接口改同步后在**线程池**里跑，
        #   同一连接被多线程用会报 sqlite3.InterfaceError: bad parameter or other API misuse ✗
        #   统一走 store._query / _exec（内部有锁）✓
        return [dict(r) for r in self.store._query("SELECT * FROM kbs ORDER BY id")]

    def get(self, slug: str) -> dict | None:
        rows = self.store._query(
            "SELECT * FROM kbs WHERE slug=? OR title=? ORDER BY id LIMIT 1", (slug, slug))
        return dict(rows[0]) if rows else None

    def create(self, slug: str, title: str, dim: int = 768, note: str = "") -> dict:
        from .store import Store                      # noqa: PLC0415

        slug = (slug or "").strip()
        if not slug or not slug.replace("-", "").replace("_", "").isalnum():
            raise ValueError("slug 只能是字母数字-_")
        if self.get(slug):
            raise ValueError("知识库已存在：%s" % slug)
        path = self.path_of(slug)
        st = Store(self.cfg, path)                     # 建表（schema 与主库一致）
        try:
            st.set_meta("dim", str(int(dim)))
            st.set_meta("kb_slug", slug)
        finally:
            st.close()
        now = time.time()
        self.store._exec(
            "INSERT INTO kbs(slug,title,file,dim,note,state,created_at,updated_at)"
            " VALUES(?,?,?,?,?,'ready',?,?)",
            (slug, title, path.name, int(dim), note, now, now))
        log.info("知识库已建：%s（%s）→ %s", title, slug, path)
        return self.get(slug)

    def ensure_defaults(self) -> list[dict]:
        for slug, title in DEFAULT_KBS:
            if not self.get(slug):
                self.create(slug, title)
        return self.rows()

    def delete(self, slug: str, purge_file: bool = True) -> dict:
        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        self.store._exec("DELETE FROM folder_kb WHERE kb_id=?", (kb["id"],))
        self.store._exec("DELETE FROM kb_acl WHERE kb_id=?", (kb["id"],))
        self.store._exec("DELETE FROM kbs WHERE id=?", (kb["id"],))
        st = self._stores.pop(kb["slug"], None)
        if st is not None:
            st.close()
        path = self.path_of(kb["slug"])
        if purge_file and path.exists():
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(path) + suffix)
                if p.exists():
                    p.unlink()
        return kb

    # ---------- 分库 Store ----------
    def open(self, slug: str):
        """打开（并缓存）某个分库的 Store。"""
        from .store import Store                      # noqa: PLC0415

        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        st = self._stores.get(kb["slug"])
        if st is None:
            st = Store(self.cfg, self.path_of(kb["slug"]))
            self._stores[kb["slug"]] = st
        return st

    def close_all(self) -> None:
        for st in self._stores.values():
            try:
                st.close()
            except Exception:                          # noqa: BLE001
                pass
        self._stores.clear()

    def describe(self, slug: str) -> dict:
        """给界面用的一条完整描述（规模 + 占用 + 挂载的文件夹）。"""
        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        path = self.path_of(kb["slug"])
        item = dict(kb)
        item["bytes"] = disk_usage(path)
        # ★ 2026-11-20：以前这里 self.open() 建一个完整 Store（建 FTS、载矩阵，每个库 10+ 秒），
        #   列表 4 个库就要 60 秒，界面直接超时 ✗ → 改成只读连接数一眼 ✓
        item["stats"] = stats_of_path(path) if path.exists() else {"error": "文件不存在"}
        item["folder_count"] = len(self.folders_of(kb["slug"]))
        item["acl"] = self.acl_list(kb["slug"])
        item["policy"] = self.policy_of(kb["slug"])
        return item

    def rename(self, slug: str, title: str) -> None:
        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        if not (title or "").strip():
            raise ValueError("名字不能空着")
        self.store._exec("UPDATE kbs SET title=?, updated_at=? WHERE id=?",
                         (title.strip(), time.time(), kb["id"]))

    def close(self, slug: str) -> None:
        """关掉某个分库的缓存连接（删库/打完包要放手时用）。"""
        kb = self.get(slug)
        key = kb["slug"] if kb else slug
        st = self._stores.pop(key, None)
        if st is not None:
            try:
                st.close()
            except Exception:                          # noqa: BLE001
                pass

    # ---------- 文件夹归属 ----------
    def folders_of(self, slug: str) -> list[dict]:
        kb = self.get(slug)
        if not kb:
            return []
        rows = self.store._query(
            "SELECT folder_id, kb_folder_id, added_at FROM folder_kb WHERE kb_id=?"
            " ORDER BY folder_id", (kb["id"],))
        out = []
        for r in rows:
            item = dict(r)
            main = self.store.get_folder(int(item["folder_id"]))
            if main:
                item["path"] = main["path"]
                item["config"] = main["config"]
            out.append(item)
        return out

    def kb_of_folder(self, folder_id: int) -> dict | None:
        rows = self.store._query(
            "SELECT k.* FROM folder_kb f JOIN kbs k ON k.id=f.kb_id WHERE f.folder_id=?",
            (int(folder_id),))
        return dict(rows[0]) if rows else None

    def assign_folder(self, folder_id: int, slug: str) -> dict:
        """把主库的一个文件夹挂到某个知识库：分库里建同路径的 folders 行。"""
        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        main = self.store.get_folder(int(folder_id))
        if not main:
            raise ValueError("主库里没有这个文件夹：%s" % folder_id)
        st = self.open(kb["slug"])
        kb_fid = st.add_folder(main["path"], main.get("config") or {},
                               category=main.get("category") or "")
        self.store._exec(
            "INSERT INTO folder_kb(folder_id,kb_id,kb_folder_id,added_at)"
            " VALUES(?,?,?,?) ON CONFLICT(folder_id) DO UPDATE SET"
            " kb_id=excluded.kb_id, kb_folder_id=excluded.kb_folder_id",
            (int(folder_id), kb["id"], int(kb_fid), time.time()))
        return {"kb": kb, "kb_folder_id": kb_fid, "path": main["path"]}

    def unassign_folder(self, folder_id: int) -> bool:
        rows = self.store._query(
            "SELECT kb_folder_id FROM folder_kb WHERE folder_id=?", (int(folder_id),))
        if not rows:
            return False
        self.store._exec("DELETE FROM folder_kb WHERE folder_id=?", (int(folder_id),))
        return True

    # ---------- 权限 ----------
    def acl_set(self, slug: str, user_id: int, perm: str = "read") -> None:
        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        self.store._exec(
            "INSERT INTO kb_acl(kb_id,user_id,perm) VALUES(?,?,?)"
            " ON CONFLICT(kb_id,user_id) DO UPDATE SET perm=excluded.perm",
            (kb["id"], int(user_id), perm))

    def acl_list(self, slug: str) -> list[dict]:
        kb = self.get(slug)
        if not kb:
            return []
        return [dict(r) for r in self.store._query(
            "SELECT user_id, perm FROM kb_acl WHERE kb_id=? ORDER BY user_id", (kb["id"],))]

    # ---------- 隐私策略 ----------
    def policy_of(self, slug: str) -> dict:
        kb = self.get(slug)
        if not kb:
            return {}
        raw = kb.get("policy") or ""
        try:
            data = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}

    def set_policy(self, slug: str, policy: dict) -> dict:
        kb = self.get(slug)
        if not kb:
            raise ValueError("没有这个知识库：%s" % slug)
        payload = json.dumps(policy or {}, ensure_ascii=False)
        self.store._exec("UPDATE kbs SET policy=?, updated_at=? WHERE id=?",
                         (payload, time.time(), kb["id"]))
        return self.policy_of(slug)

    def allowed_slugs(self, user_id: int | None = None,
                      local: bool = False) -> list[str]:
        """某用户能打开哪些库。

        规则：没有任何 ACL 记录的库 = 所有人可读（避免升级后突然搜不到）；
        有记录的库只对记录里的 user_id 和 0（所有人）开放。
        匿名（user_id=None）只有本机（local=True，免登录的开发副本）才全给 ✓
        """
        out = []
        for kb in self.rows():
            acl = self.acl_list(kb["slug"])
            if local and user_id is None:
                out.append(kb["slug"])
                continue
            if not acl:
                out.append(kb["slug"])
                continue
            uid = 0 if user_id is None else int(user_id)
            if any(int(a["user_id"]) in (0, uid) for a in acl):
                out.append(kb["slug"])
        return out


def stats_of_path(path) -> dict:
    """只读连接数一下分库的规模（毫秒级，不建 Store、不建 FTS）✓"""
    try:
        con = sqlite3.connect("file:%s?mode=ro" % str(path).replace("\\", "/"),
                              uri=True, timeout=3)
    except Exception as exc:                                  # noqa: BLE001
        return {"error": "打不开：%s" % exc}
    try:
        def _n(sql: str) -> int:
            try:
                row = con.execute(sql).fetchone()
                return int(row[0] or 0) if row else 0
            except Exception:                                 # noqa: BLE001
                return 0

        return {"files": _n("SELECT COUNT(*) FROM files"),
                "chunks": _n("SELECT COUNT(*) FROM chunks"),
                "folders": _n("SELECT COUNT(*) FROM folders")}
    finally:
        try:
            con.close()
        except Exception:                                     # noqa: BLE001
            pass


def stats_of(store) -> dict:
    """分库的规模统计（文件数 / 片段数 / 文件夹数）。"""
    try:
        files = store._query("SELECT COUNT(*) FROM files")[0][0]
        chunks = store._query("SELECT COUNT(*) FROM chunks")[0][0]
        folders = store._query("SELECT COUNT(*) FROM folders")[0][0]
    except sqlite3.Error as exc:                     # 半建状态的库
        return {"error": str(exc)}
    return {"files": files, "chunks": chunks, "folders": folders}


def disk_usage(path: Path) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            total += p.stat().st_size
    return total

"""跨知识库搜索（4.0）。

每个知识库是一个独立库文件，**没授权的库不会被打开**（权限即隔离）。
命中合并用 RRF：先按库各自排序，再按排名融合，不比较不同库的分数量纲。
"""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger("eg2.kbsearch")


def _rrf(rankings: dict[str, list[str]], k: int = 60) -> dict[str, float]:
    fused: dict[str, float] = {}
    for ids in rankings.values():
        for rank, key in enumerate(ids):
            fused[key] = fused.get(key, 0.0) + 1.0 / (k + rank + 1)
    return fused


def search_kbs(cfg, hub, engine, slugs: list[str], query: str,
               top_k: int = 30, exts: list[str] | None = None) -> dict[str, Any]:
    """在若干知识库里搜同一个查询，合并成一个结果列表。

    返回结构与 Searcher.search() 一致，额外带 kbs / kb_errors 字段。
    """
    from .searcher import Searcher                 # noqa: PLC0415

    started = time.perf_counter()
    query = (query or "").strip()
    if not query or not slugs:
        return {"query": query, "count": 0, "results": [], "elapsed": 0.0, "kbs": []}

    per_kb: dict[str, dict] = {}
    errors: dict[str, str] = {}
    for slug in slugs:
        try:
            st = hub.open(slug)
        except Exception as exc:                    # noqa: BLE001
            errors[slug] = str(exc)
            continue
        try:
            data = Searcher(cfg, st, engine).search(query, top_k=top_k, exts=exts)
        except Exception as exc:                    # noqa: BLE001 — 一个库坏了不能拖垮整体
            log.warning("知识库 %s 搜索失败：%s", slug, exc)
            errors[slug] = str(exc)
            continue
        per_kb[slug] = data

    by_key: dict[str, dict] = {}
    rankings: dict[str, list[str]] = {}
    for slug, data in per_kb.items():
        keys: list[str] = []
        for item in data.get("results") or []:
            key = "%s:%s" % (slug, item.get("id"))
            row = dict(item)
            row["kb"] = slug
            row["id"] = key                          # 防止不同库 id 撞车
            row["kb_file_id"] = item.get("id")
            by_key[key] = row
            keys.append(key)
        rankings[slug] = keys

    fused = _rrf(rankings)
    top = max(fused.values()) if fused else 1.0
    merged: list[dict] = []
    for key, score in sorted(fused.items(), key=lambda kv: -kv[1]):
        row = by_key.get(key)
        if not row:
            continue
        row = dict(row)
        row["score"] = round(score / (top or 1.0) * 100, 2)
        merged.append(row)
    merged = merged[:top_k]

    titles = {kb["slug"]: kb["title"] for kb in hub.rows()}
    for row in merged:
        row["kb_title"] = titles.get(row.get("kb"), row.get("kb"))

    return {
        "query": query,
        "count": len(merged),
        "results": merged,
        "elapsed": round(time.perf_counter() - started, 3),
        "kbs": list(per_kb),
        "kb_errors": errors,
    }

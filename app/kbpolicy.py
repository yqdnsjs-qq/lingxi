"""4.0：知识库的「不联网」策略（隐私类资料用）。

原则：**默认拒绝**。一个库标了 `offline: true`，它的内容就不许出现在任何
离开本机的调用里（外部大模型、Dify、联网搜索、外部打标模型）。
所有拦截都写进 `logs/offline-audit.log`——隐私需求要能自证。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("eg2.kbpolicy")

HOUSE_NETS = ("127.0.0.0/8", "::1/128", "192.168.0.0/16",
              "10.0.0.0/8", "172.16.0.0/12")

DEFAULTS = {
    "offline": False,        # 不联网（存档资料）
    "allow_web": False,      # 允许把问题发到联网搜索
    "allow_llm": False,      # 允许把检索到的内容发给外部大模型
    "allow_caption": False,  # 允许用外部模型给图片打标
    # 允许作答的模型地址（可自定义）：默认本机 + 局域网，公网不放行
    "allow_hosts": list(HOUSE_NETS),
}


def normalize(policy: dict | None) -> dict:
    out = dict(DEFAULTS)
    out["allow_hosts"] = list(DEFAULTS["allow_hosts"])
    if isinstance(policy, dict):
        for k in ("offline", "allow_web", "allow_llm", "allow_caption"):
            if k in policy:
                out[k] = bool(policy[k])
        if "allow_hosts" in policy:
            raw = policy.get("allow_hosts") or []
            if isinstance(raw, str):
                raw = [x.strip() for x in raw.replace("，", ",").split(",")]
            out["allow_hosts"] = [str(x).strip() for x in raw if str(x).strip()]
        # 不联网时三个出口一律跟随 offline，除非显式放开
        if out["offline"]:
            for k in ("allow_web", "allow_llm", "allow_caption"):
                if k not in policy:
                    out[k] = False
    return out


def host_allowed(url_or_host: str, allow_hosts) -> bool:        # noqa: ANN001
    """这个模型地址在不在用户允许的名单里。

    规则（任一命中即可）：
      1. 127.0.0.1 / localhost / ::1  —— 永远是「本机」，无论如何放行
      2. 名单里的 CIDR 命中（192.168.1.0/24、10.0.0.0/8 …）
      3. 名单里的主机名原样相等（大小写不敏感），支持 *.lan 这种通配
    """
    import ipaddress                                         # noqa: PLC0415

    text = str(url_or_host or "").strip()
    host = text
    if "://" in text:
        try:
            host = urlsplit(text).hostname or text
        except ValueError:
            host = text
    else:
        host = text.split("/")[0]
        if host.count(":") == 1:                              # 192.168.1.10:8000
            host = host.split(":")[0]
    host = (host or "").strip("[]").lower()
    if not host:
        return False
    if host in ("127.0.0.1", "localhost", "::1", "0:0:0:0:0:0:0:1"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    for item in (allow_hosts or []):
        pat = str(item).strip().lower()
        if not pat:
            continue
        if ip is not None:
            try:
                if ip in ipaddress.ip_network(pat, strict=False):
                    return True
            except ValueError:
                pass
        if pat.startswith("*.") and host.endswith(pat[1:]):
            return True
        if host == pat:
            return True
    return False


def policy_of(cfg, store, slug: str) -> dict:                  # noqa: ANN001
    from .kb import KbHub                                     # noqa: PLC0415

    try:
        return normalize(KbHub(cfg, store).policy_of(slug))
    except Exception:                                         # noqa: BLE001
        return dict(DEFAULTS)


def is_offline(cfg, store, slug: str) -> bool:                 # noqa: ANN001
    return bool(policy_of(cfg, store, slug).get("offline"))


def offline_slugs(cfg, store, slugs) -> list[str]:             # noqa: ANN001
    return [s for s in (slugs or []) if is_offline(cfg, store, s)]


def audit(kb: str, what: str, detail: str) -> None:
    try:
        path = Path("logs/offline-audit.log")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write("%s\t%s\t%s\t%s\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), kb, what, detail.replace("\n", " ")[:300]))
    except Exception as exc:                                   # noqa: BLE001
        log.warning("审计日志写不进去：%s", exc)


def offline_store(cfg, store) -> str:                           # noqa: ANN001
    """这个 store 如果是某个「不联网」库的分库，返回它的 slug；否则空串。

    用于索引/打标这类「按库跑」的流程：分库路径形如 data/index/kb/<slug>.db，
    拿文件名回注册表查策略即可，不需要调用方自己传库名。
    """
    try:
        p = Path(store.path).resolve()
    except Exception:                                          # noqa: BLE001
        return ""
    kbdir = (Path(cfg.db_path).parent / "kb").resolve()
    if p.parent != kbdir:
        return ""
    slug = p.stem
    try:
        return slug if is_offline(cfg, None, slug) else ""
    except Exception:                                          # noqa: BLE001
        return ""


def kb_folder_ids(cfg, store, slugs) -> set[int]:               # noqa: ANN001
    """这些库挂着的文件夹（主库 folder_id）——把检索范围收窄到它们。"""
    from .kb import KbHub                                      # noqa: PLC0415

    out: set[int] = set()
    try:
        h = KbHub(cfg, store)
        for s in (slugs or []):
            for f in h.folders_of(str(s)):
                out.add(int(f["folder_id"]))
    except Exception:                                          # noqa: BLE001
        return set()
    return out


def offline_folder_ids(cfg, store) -> set[int]:                 # noqa: ANN001
    """所有「不联网」库挂着的文件夹（主库 folder_id）。

    问答时把这些人从检索范围里剔掉——不是靠「库」这一层过滤，而是靠文件夹，
    因为聊天走的是「可见文件夹 → 向量检索」这条老路。
    """
    from .kb import KbHub                                      # noqa: PLC0415

    out: set[int] = set()
    try:
        h = KbHub(cfg, store)
        for kb in h.rows():
            if is_offline(cfg, store, kb["slug"]):
                for f in h.folders_of(kb["slug"]):
                    out.add(int(f["folder_id"]))
    except Exception:                                          # noqa: BLE001
        return set()
    return out


def is_loopback_url(url: str) -> bool:
    """模型地址是不是就在本机（127.0.0.1 / localhost / ::1）。

    本机的 llama.cpp 也算「没出机器」，所以「不联网」库允许它作答 ✓
    """
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    return host in ("127.0.0.1", "localhost", "::1", "0:0:0:0:0:0:0:1")


def force_local(cfg, store, slugs, base_url: str) -> str:      # noqa: ANN001
    """上锁库 + 模型地址不在白名单 → 返回提示语（调用方据此改用本机模型）。

    2026-11-21 项目主：「需要时可以手动选上，只要把上锁的强制用本机/局域网模型即可」
    → 不再 400 拒绝，而是**自动换成本机模型**作答，并在回答里说明 ✓
    """
    bad: list[str] = []
    url = str(base_url or "")
    for s in (slugs or []):
        if not is_offline(cfg, store, s):
            continue
        pol = policy_of(cfg, store, s)
        if pol.get("allow_llm") or host_allowed(url, pol.get("allow_hosts")):
            continue
        bad.append(s)
    if not bad:
        return ""
    names = "、".join(bad)
    audit(names, "llm", "强制改用本机模型：%s 不在允许名单" % (url or "（空）"))
    return ("「%s」限定不联网，已自动改用本机模型作答（%s 不在允许名单）"
            % (names, url or "空地址"))


def guard_llm(cfg, store, slugs, base_url: str) -> list[str]:   # noqa: ANN001
    """「不联网」库 + 不在白名单里的模型地址 → 拒绝。

    白名单由用户自己定（policy.allow_hosts），默认本机 + 局域网；
    命中白名单就当「没出局域网」，放行 ✓
    """
    from fastapi import HTTPException                          # noqa: PLC0415

    url = str(base_url or "")
    bad: list[str] = []
    allowed_by: list[str] = []
    for s in (slugs or []):
        if not is_offline(cfg, store, s):
            continue
        pol = policy_of(cfg, store, s)
        if pol.get("allow_llm") or host_allowed(url, pol.get("allow_hosts")):
            allowed_by.append(s)
            continue
        bad.append(s)
    if bad:
        names = "、".join(bad)
        audit(names, "llm", "请求被拒：不在允许名单里的地址 %s" % url)
        raise HTTPException(
            status_code=400,
            detail=("「%s」是「不联网」库：作答模型地址 %s 不在允许名单里。"
                    "到知识库页把它的主机加进「允许的模型地址」（支持 192.168.1.0/24 这种写法）。"
                    % (names, url or "（空）")))
    if allowed_by and not is_loopback_url(url):
        audit("、".join(allowed_by), "llm", "放行：白名单地址 %s" % url)
    return bad


def guard(cfg, store, slugs, what: str) -> list[str]:          # noqa: ANN001
    """命中「不联网」库就抛 400（调用方据此拒绝本次请求）。

    what: chat / web / llm / dify / caption —— 写审计时用它区分出口。
    返回被拦下的库（不抛异常时就是空列表）。
    """
    from fastapi import HTTPException                          # noqa: PLC0415

    hits = [s for s in (slugs or [])
            if is_offline(cfg, store, s) and not policy_of(cfg, store, s).get(
                {"chat": "allow_llm", "web": "allow_web", "llm": "allow_llm",
                 "dify": "allow_llm", "caption": "allow_caption"}.get(what, "allow_llm"),
                False)]
    if hits:
        names = "、".join(hits)
        audit(names, what, "请求被拒：库标记为「不联网」")
        raise HTTPException(
            status_code=400,
            detail=("「%s」限定本机：只支持本地检索与查看，不能用于问答、联网搜索或外部模型。"
                    % names))
    return hits

"""界面可切换的设置项与「运行模式」预设。

每个设置项都标了生效方式：
  live    立即生效（下一次编码 / 扫描就用新值）
  reload  需要重新加载模型（换设备、精度、模态）
  reindex 需要重建索引（换向量维度）
"""
from __future__ import annotations

import logging

from .config import Config

log = logging.getLogger("eg2.settings")

LIVE, RELOAD, REINDEX = "live", "reload", "reindex"

MODALITY_OPTIONS = [
    {"value": "full", "label": "全模态（文本+图片+音频+视频）"},
    {"value": "text_image", "label": "文本 + 图片"},
    {"value": "text_audio", "label": "文本 + 音频"},
    {"value": "text", "label": "仅文本（最快最省显存）"},
]

SCHEMA = [
    {
        "group": "模型",
        "note": "换设备、精度或处理的内容类型后，需要重新加载搜索模型。",
        "items": [
            {"key": "model.modality", "label": "搜索模型加载哪些能力", "type": "select",
             "options": MODALITY_OPTIONS, "effect": RELOAD,
             "help": "加载的能力越多，占用的显存通常越多。"},
            {"key": "model.device", "label": "运行设备", "type": "select", "effect": RELOAD,
             "options": [{"value": "auto", "label": "自动（有显卡就用显卡）"},
                         {"value": "cuda", "label": "只用显卡 CUDA"},
                         {"value": "cpu", "label": "只用 CPU"}],
             "help": "用处理器可以空出显卡，搜索时处理文字和图片会慢一些。"},
            {"key": "model.dtype", "label": "数值精度", "type": "select", "effect": RELOAD,
             "options": [{"value": "auto", "label": "自动（显卡 bfloat16 / CPU float32）"},
                         {"value": "bfloat16", "label": "bfloat16"},
                         {"value": "float32", "label": "float32"}],
             "help": "自动会按运行设备选择精度。遇到兼容问题时可以手动选。"},
            {"key": "model.batch_size", "label": "搜索模型每批处理数量", "type": "number",
             "min": 1, "max": 64, "step": 1, "effect": LIVE,
             "help": "遇到显存不足时，可以调小每批处理数量。"},
        ],
    },
    {
        "group": "文件索引",
        "note": "文件处理规则在下一次扫描时使用。默认向量维度只影响新添加的文件夹。",
        "items": [
            {"key": "search.index_dim", "label": "新建文件夹的默认向量维度", "type": "select",
             "effect": LIVE,
             "options": [{"value": "128", "label": "128 维（占用较少）"},
                         {"value": "256", "label": "256 维"},
                         {"value": "512", "label": "512 维"},
                         {"value": "768", "label": "768 维（占用较多）"}],
             "help": "以后添加且沿用默认值的文件夹会用这个维度。"
                     "已有文件夹继续用原来的设置。"},
            {"key": "search.index_images", "label": "索引图片内容", "type": "switch",
             "effect": LIVE, "help": "打开后可以用“蓝色圆形图案”这类描述搜到图片"},
            {"key": "search.index_audio", "label": "索引音频内容", "type": "switch",
             "effect": LIVE, "help": "按声音特征搜索音频。找录音里的某句话需要语音转文字。"},
            {"key": "search.index_video", "label": "索引视频内容", "type": "switch",
             "effect": LIVE, "help": "抽取部分视频画面用于搜索。视频多时会扫得更久。"},
            {"key": "search.max_file_mb", "label": "读取正文的大小上限(MB)", "type": "number",
             "min": 1, "max": 500, "step": 1, "effect": LIVE,
             "help": "超过这个大小的文件只记录文件名。"},
            {"key": "search.max_chunks_per_file", "label": "每个文件最多处理多少段", "type": "number",
             "min": 1, "max": 200, "step": 1, "effect": LIVE,
             "help": "超过这个数量时，长文后面的内容可能搜不到。"},
            {"key": "search.chunk_chars", "label": "每段大约多少字", "type": "number",
             "min": 200, "max": 4000, "step": 100, "effect": LIVE,
             "help": "长文会先分段。段落越短，索引保存的段数通常越多。"},
            {"key": "search.batch_size", "label": "扫描时每批处理数量", "type": "number",
             "min": 1, "max": 128, "step": 1, "effect": LIVE,
             "help": "遇到显存不足时，可以调小每批处理数量。"},
            {"key": "search.auto_scan_on_start", "label": "启动时检查新文件", "type": "switch",
             "effect": LIVE, "help": "下次启动服务时生效"},
        ],
    },
    {
        "group": "服务",
        "items": [
            {"key": "encoding.default_prompt", "label": "编码接口的默认任务", "type": "select",
             "effect": LIVE,
             "options": [{"value": "none", "label": "none（不加上下文）"},
                         {"value": "SearchQuery", "label": "SearchQuery（检索查询）"},
                         {"value": "Document", "label": "Document（文档）"},
                         {"value": "Classification", "label": "Classification（分类）"},
                         {"value": "Clustering", "label": "Clustering（聚类）"},
                         {"value": "SentenceSimilarity", "label": "SentenceSimilarity（相似度）"}],
             "help": "调用 /v1/embeddings 时没指定任务，接口就用这里的选项。"},
            {"key": "server.open_browser", "label": "启动后打开灵犀网页", "type": "switch",
             "effect": LIVE, "help": "下次启动服务时生效"},
        ],
    },
    {
        "group": "多人使用",
        "note": "只影响这台电脑上的账号。",
        "items": [
            {"key": "multi.local_strict", "label": "按账号显示本机资料",
             "type": "select", "effect": LIVE,
             "options": [
                 {"value": "yes",
                  "label": "只看自己的资料和共享给我的资料"},
                 {"value": "no",
                  "label": "本机账号都能看本机资料"},
             ],
             "help": "多人共用这台电脑时，可以按账号分开资料。保存后重启本机服务生效。"},
        ],
    },
    {
        "group": "服务器连接",
        "note": "只在本机显示：告诉本机往哪台服务器同步（服务器上不需要这个）",
        "local_only": True,
        "items": [
            {"key": "sync.server", "label": "服务器地址", "type": "text",
             "effect": LIVE,
             "placeholder": "http://192.168.1.10:8199",
             "help": "带 http:// 和端口。服务器换了 IP 或换了机器，改这里即可，"
                     "下次同步就用新地址 ✓（改完不用重启）"},
            {"key": "sync.user", "label": "同步账号（可选）", "type": "text",
             "effect": LIVE, "placeholder": "留空用密钥",
             "help": "用密钥访问时可以不填"},
        ],
    },

]

PRESETS = [
    {
        "id": "lite",
        "name": "省显存",
        "desc": "只加载文本模型（270M），图片/音频/视频都不索引",
        "values": {
            "model.modality": "text",
            "model.batch_size": "4",
            "search.index_images": "no",
            "search.index_audio": "no",
            "search.index_video": "no",
            "search.batch_size": "8",
            "search.max_chunks_per_file": "20",
        },
    },
    {
        "id": "balanced",
        "name": "均衡（推荐）",
        "desc": "文本 + 图片，日常找文件最实用",
        "values": {
            "model.modality": "full",
            "model.batch_size": "8",
            "search.index_images": "yes",
            "search.index_audio": "no",
            "search.index_video": "no",
            "search.batch_size": "16",
            "search.max_chunks_per_file": "40",
        },
    },
    {
        "id": "full",
        "name": "全功能",
        "desc": "文本 + 图片 + 音频 + 视频，索引最慢、最占显存",
        "values": {
            "model.modality": "full",
            "model.batch_size": "8",
            "search.index_images": "yes",
            "search.index_audio": "yes",
            "search.index_video": "yes",
            "search.batch_size": "16",
            "search.max_chunks_per_file": "40",
        },
    },
]

_BY_KEY = {item["key"]: item for group in SCHEMA for item in group["items"]}


def current_values(cfg: Config) -> dict[str, str]:
    values = {}
    for key, item in _BY_KEY.items():
        section, _, option = key.partition(".")
        raw = cfg._get(section, option, "").strip()
        if item["type"] == "switch":
            if not raw:
                values[key] = "yes" if _default_bool(item) else "no"
            else:
                values[key] = "yes" if raw.lower() in ("1", "yes", "true", "on", "y") else "no"
        elif not raw:
            values[key] = _default_value(item)
        else:
            values[key] = raw
    return values


def _default_bool(item) -> bool:
    return item["key"] in ("search.index_images", "search.auto_scan_on_start",
                           "server.open_browser")


def _default_value(item) -> str:
    defaults = {
        "model.modality": "full", "model.device": "auto", "model.dtype": "auto",
        "model.batch_size": "8", "search.index_dim": "256",
        "search.max_file_mb": "20", "search.max_chunks_per_file": "40",
        "search.chunk_chars": "800", "search.batch_size": "16",
        "encoding.default_prompt": "none",
    }
    if item["type"] == "switch":
        return "yes" if _default_bool(item) else "no"
    return defaults.get(item["key"], "")


def validate(updates: dict) -> tuple[dict[str, str], list[str]]:
    """过滤非法项，返回 (合法值, 错误说明)。"""
    clean: dict[str, str] = {}
    errors: list[str] = []
    for key, value in updates.items():
        item = _BY_KEY.get(key)
        if item is None:
            errors.append(f"未知设置项：{key}")
            continue
        text = str(value).strip()
        if item["type"] == "switch":
            clean[key] = "yes" if text.lower() in ("1", "yes", "true", "on", "y") else "no"
        elif item["type"] == "select":
            allowed = {opt["value"] for opt in item["options"]}
            if text not in allowed:
                errors.append(f"{item['label']} 只能是 {'/'.join(sorted(allowed))}")
                continue
            clean[key] = text
        elif item["type"] == "number":
            try:
                number = int(float(text))
            except ValueError:
                errors.append(f"{item['label']} 必须是数字")
                continue
            low, high = item.get("min", 0), item.get("max", 10**9)
            if not low <= number <= high:
                errors.append(f"{item['label']} 需要在 {low}-{high} 之间")
                continue
            clean[key] = str(number)
    return clean, errors


def active_preset(cfg: Config) -> str | None:
    values = current_values(cfg)
    for preset in PRESETS:
        if all(values.get(k) == v for k, v in preset["values"].items()):
            return preset["id"]
    return None


def apply(cfg: Config, updates: dict) -> dict:
    """校验并写入 config.ini，返回生效情况。"""
    clean, errors = validate(updates)
    if errors:
        return {"ok": False, "errors": errors}

    effects = {_BY_KEY[key]["effect"] for key in clean}
    cfg.update(clean)
    log.info("设置已更新：%s", ", ".join(f"{k}={v}" for k, v in clean.items()))
    return {
        "ok": True,
        "applied": clean,
        "need_reload": RELOAD in effects,
        "need_reindex": REINDEX in effects,
        "values": current_values(cfg),
        "active_preset": active_preset(cfg),
    }

"""Explicit, local per-conversation model switching commands."""
from __future__ import annotations

import re

_SWITCH = ("切换", "换成", "换用", "改用", "使用", "选用")


def resolve(text: str, rows: list[dict]) -> dict | None:
    text = (text or "").strip().lower()
    if not any(word in text for word in _SWITCH):
        return None
    hits = []
    for row in rows:
        if row.get("kind") not in ("image", "3d"):
            continue
        aliases = {str(row.get("key") or ""), str(row.get("name") or "").split(" · ")[0]}
        if row.get("key") == "z_image":
            aliases.update(("z-image turbo", "z image turbo", "zimage turbo", "z-image", "zimage"))
        for alias in sorted(aliases, key=len, reverse=True):
            alias = alias.strip().lower()
            if not alias:
                continue
            pattern = re.escape(alias)
            if alias[0].isascii() and alias[0].isalnum():
                pattern = r"(?<![a-z0-9_])" + pattern
            if alias[-1].isascii() and alias[-1].isalnum():
                pattern += r"(?![a-z0-9_])"
            if re.search(pattern, text):
                hits.append((len(alias), row))
                break
    if not hits:
        return None
    longest = max(length for length, _ in hits)
    matches = [row for length, row in hits if length == longest]
    if len(matches) != 1:
        return {"error": "模型名称有歧义，请使用设置中显示的完整名称。"}
    row = matches[0]
    if not row.get("installed"):
        return {"error": f"{row.get('name') or row['key']} 尚未安装完整，请先在模型管理中安装。"}
    return {"field": "image_model" if row["kind"] == "image" else "model_3d",
            "key": row["key"], "name": row.get("name") or row["key"]}

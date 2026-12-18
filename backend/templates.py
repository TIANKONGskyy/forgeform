# -*- coding: utf-8 -*-
"""P0-3 模板 / 一键同款（2026-12-18）。

参考 ComfyUI 的「模板即 JSON + 少量可懂参数」与国内商业化软件的「模板/同款」：
每个模板 = 一个参数化工作流（输入 + 默认提示词 + 执行器），旧创作空间里只暴露
「选模板 → 参考图/提示词 → 一键同款」，结果进当前作品候选/对话/资产。

五个模板（v1）：
  figure    手办化          参考图 → 3D 手办（Hunyuan3D，本机）
  cutout_bg 抠图换背景      参考图 → 透明抠图 + 浅色背景（BiRefNet + CPU 合成）
  sticker   透明贴纸/表情包 参考图 → 透明底 + 白色描边（BiRefNet + PIL）
  product   产品图          描述 → 棚拍产品图（本机出图，仅图片）
  ornament  3D 摆件        描述 → 出图 → 3D 摆件（本机出图 + 3D）
"""
from __future__ import annotations

TEMPLATES: dict[str, dict] = {
    "figure": {
        "id": "figure", "icon": "🧍", "name": "手办化",
        "desc": "把参考图做成 3D 手办（保留造型/配色；直接本机 3D 建模，约 1–4 分钟）。"
                "需要参考图：可上传，或用当前选中的图。",
        "requires": "image", "engine": "figure3d",
        "prompt": "把参考图做成收藏级 3D 手办：保留原有造型、比例与配色，细节清晰，适合摆件。",
        "eta": "约 1–4 分钟（本机 3D）",
    },
    "cutout_bg": {
        "id": "cutout_bg", "icon": "🖼", "name": "抠图换背景",
        "desc": "抠出主体换浅色背景（BiRefNet + CPU 合成，约 4–8 秒）；结果自动设为当前参考图，可继续生成 3D。",
        "requires": "image", "engine": "cutout_bg",
        "prompt": "",
        "bg_color": "#f2ede2",
        "eta": "约 4–8 秒",
    },
    "sticker": {
        "id": "sticker", "icon": "😀", "name": "透明贴纸 / 表情包",
        "desc": "抠图 + 白色描边，输出透明底 PNG（约 4–8 秒）；可直接当贴纸/表情包，也可继续生成 3D。",
        "requires": "image", "engine": "sticker",
        "prompt": "",
        "border": 14,
        "eta": "约 4–8 秒",
    },
    "sticker_pack": {
        "id": "sticker_pack", "icon": "🎁", "name": "表情包套图",
        "desc": "参考图 → 一套表情包：6 张透明 PNG + 6 个弹跳 GIF + 拼图预览 + ZIP（约 10–15 秒）。"
                "提示词栏填表情文字（逗号分隔，如「收到，好的，谢谢，震惊，无语，加油」，留空=默认 6 个）。",
        "requires": "image", "engine": "sticker_pack",
        "prompt": "收到，好的，谢谢，震惊，无语，加油",
        "eta": "约 10–15 秒（抠图+合成）",
    },
    "product": {
        "id": "product", "icon": "📦", "name": "产品图",
        "desc": "用一句话描述产品 → 棚拍产品图（本机出图，约 30–60 秒；不建模）。"
                "提示词可直接改，比如「白色陶瓷马克杯，浅色台面，柔和灯光」。",
        "requires": "prompt", "engine": "image",
        "prompt": "产品摄影：一个白色陶瓷马克杯放在浅色台面上，柔和棚拍灯光，干净背景，高细节，85mm 镜头",
        "eta": "约 30–60 秒",
    },
    "ornament": {
        "id": "ornament", "icon": "🗿", "name": "3D 摆件",
        "desc": "用一句话描述摆件 → 先出图、再自动 3D 建模（约 2–5 分钟；出图后自动选第一张继续建模）。"
                "提示词可直接改，比如「一个圆滚滚的柴犬摆件，纯色背景」。",
        "requires": "prompt", "engine": "image3d",
        "prompt": "一个可爱的收藏级 3D 摆件：圆滚滚的柴犬，造型完整、轮廓清晰、纯色背景，适合 3D 打印",
        "eta": "约 2–5 分钟（出图 + 3D）",
    },
}

ORDER = ["figure", "cutout_bg", "sticker", "sticker_pack", "product", "ornament"]


def list_templates() -> list[dict]:
    return [dict(TEMPLATES[k]) for k in ORDER if k in TEMPLATES]


def choices() -> list[tuple[str, str]]:
    """给 Gradio Dropdown 的 (显示, 值) 列表。"""
    return [(f"{TEMPLATES[k]['icon']} {TEMPLATES[k]['name']}", k) for k in ORDER]


def get(tid: str) -> dict:
    key = str(tid or "").strip()
    if key in TEMPLATES:
        return dict(TEMPLATES[key])
    # 允许直接传显示名（旧值/外部调用）
    for k, t in TEMPLATES.items():
        if key in (t["name"], f"{t['icon']} {t['name']}"):
            return dict(t)
    raise KeyError(f"未知模板：{tid}")


def default_prompt(tid: str) -> str:
    try:
        return str(get(tid).get("prompt") or "")
    except KeyError:
        return ""


def default_params(tid: str) -> dict:
    """模板默认高级参数（可在模板 JSON 里改）。"""
    try:
        t = get(tid)
    except KeyError:
        return {}
    eng = t.get("engine")
    if eng == "cutout_bg":
        return {"bg_color": t.get("bg_color") or "#f2ede2"}
    if eng == "sticker":
        return {"border": int(t.get("border") or 14)}
    if eng == "sticker_pack":
        return {"border": int(t.get("border") or 14), "captions": t.get("prompt") or ""}
    if eng == "image":
        return {"candidates": 3, "image_model": ""}
    if eng == "image3d":
        return {"quality": "高质量", "model_3d": "", "candidates": 3}
    if eng == "figure3d":
        return {"quality": "高质量", "model_3d": ""}
    return {}


def to_json(tid: str, *, prompt: str | None = None) -> str:
    """模板 JSON（可复制/改参数/分享；一键同款会读取其中 params）。"""
    import json as _json
    try:
        t = get(tid)
    except KeyError:
        return "{}"
    return _json.dumps({
        "id": t["id"], "name": t["name"], "engine": t["engine"],
        "prompt": t.get("prompt") if prompt is None else prompt,
        "params": default_params(t["id"]),
    }, ensure_ascii=False, indent=1)


def markdown(tid: str) -> str:
    try:
        t = get(tid)
    except KeyError:
        return "选择一个模板后点「一键同款」。"
    req = {"image": "需要参考图（上传或当前选中图）", "prompt": "需要提示词（已预填，可改）"}.get(t.get("requires"), "")
    return (f"**{t['icon']} {t['name']}** · {t.get('eta', '')}  \n"
            f"{t.get('desc', '')}  \n"
            f"<span style='opacity:.75'>输入：{req}；结果会进当前作品的候选/对话/「我的资产」。</span>")


__all__ = ["TEMPLATES", "ORDER", "list_templates", "choices", "get", "default_prompt",
           "default_params", "to_json", "markdown"]

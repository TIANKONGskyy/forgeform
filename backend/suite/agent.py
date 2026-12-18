# -*- coding: utf-8 -*-
"""自然语言 → 可编辑 op 计划（P0-A）。

只解析 P0-A 支持的 6 类直接编辑；不做整图重生成。
确定性规则优先（可审计/可测试）；复杂句拆成多个 op，同类相邻材质 op 合并为一个版本。
"""
from __future__ import annotations

import re
from typing import Any

from .ops import COLOR_NAMES, normalize_color

CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
          "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}


def _parse_number(text: str) -> float | None:
    s = str(text or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|w|k|千)?", s, re.I)
    if m:
        v = float(m.group(1))
        unit = (m.group(2) or "").lower()
        if unit in ("万", "w"):
            v *= 10000
        elif unit in ("k", "千"):
            v *= 1000
        return v
    for ch in s:
        if ch in CN_NUM:
            return float(CN_NUM[ch])
    return None


def _unit_mm(text: str, value: float) -> float:
    s = str(text or "")
    if re.search(r"厘米|cm", s, re.I):
        return value * 10.0
    if re.search(r"毫米|mm", s, re.I):
        return value
    # 注意：先判「毫米/厘米」，否则「毫米」里的「米」会被当成米（80mm→60000mm）
    if re.search(r"米|(?<![a-z])m(?![a-z])", s):
        return value * 1000.0
    return value


def _split_clauses(text: str) -> list[str]:
    raw = re.split(r"[，,；;。\n]+|(?:然后|并且|并|再|同时|接着|之后)", str(text or ""))
    return [x.strip() for x in raw if x and x.strip()]


COLOR_RE = re.compile(
    r"(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}|" +
    "|".join(re.escape(k) for k in sorted(COLOR_NAMES, key=len, reverse=True)) + r")")


def _find_color(text: str) -> str | None:
    m = COLOR_RE.search(text or "")
    if m:
        try:
            return normalize_color(m.group(1))
        except Exception:
            return None
    return None


def _finish_params(text: str) -> dict:
    p: dict[str, Any] = {}
    s = text or ""
    if re.search(r"金属|不锈钢|拉丝|阳极|铬|镜面金属", s) and not re.search(r"非金属|塑料|哑光|磨砂", s):
        p["metallic"] = 0.88
        p["roughness"] = 0.28
    if re.search(r"哑光|磨砂|亚光|雾面|不反光", s):
        p["roughness"] = 0.86
        if "metallic" not in p:
            p["metallic"] = 0.0
    if re.search(r"亮面|高光|抛光|镜面|亮光", s) and "金属" not in s:
        p["roughness"] = 0.12
        if "metallic" not in p:
            p["metallic"] = 0.05
    if re.search(r"半哑光|丝光|缎面", s):
        p["roughness"] = 0.48
    m = re.search(r"金属度\s*[:：]?\s*(\d+(?:\.\d+)?)", s)
    if m:
        p["metallic"] = max(0.0, min(1.0, float(m.group(1))))
    m = re.search(r"粗糙度\s*[:：]?\s*(\d+(?:\.\d+)?)", s)
    if m:
        p["roughness"] = max(0.0, min(1.0, float(m.group(1))))
    m = re.search(r"(?:颜色|色)\s*(?:改成|设为|换成|调成|变成|为|是|:)?\s*(#[0-9a-fA-F]{3,6}|[^\s，,。；;]{1,8})", s)
    if m:
        try:
            p["color"] = normalize_color(m.group(1))
        except Exception:
            pass
    return p


def parse_instruction(text: str, *, metrics: dict | None = None, title: str = "",
                      refs: list[str] | None = None, has_upload: bool = False) -> dict:
    """解析自然语言。返回 {ok, ops, reply, warnings}。"""
    raw = str(text or "").strip()
    refs = list(refs or [])
    if not raw and not has_upload:
        return {"ok": False, "ops": [], "reply": "请说要改什么，例如「把高度改成 60 毫米」「改成红色，哑光」「减面到 2 万」。",
                "warnings": []}
    clauses = _split_clauses(raw) if raw else []
    ops: list[dict] = []
    warnings: list[str] = []
    used_upload = False
    used_trim = False
    used_resize = False
    used_decimate = False
    used_rename = False

    # 带图上传：默认理解为贴图（除非明确在说颜色/尺寸等且没提图）
    if has_upload and not re.search(r"颜色|改色|改尺寸|高度|减面|切底|改名|金属|哑光", raw):
        ops.append({"op": "mesh.set_texture", "params": {"_use_upload": True}})
        used_upload = True
        if not raw:
            return {"ok": True, "ops": ops, "reply": "用上传的图片做正面投影贴图。", "warnings": []}

    for clause in clauses:
        c = clause.strip()
        if not c:
            continue
        handled = False

        # 1) 改名（优先，避免「改名为 XX」被其它规则误吃）
        m = re.search(r"(?:改名(?:为|成|叫)?|重命名(?:为|成)?|名字(?:改成|改为|设为|叫)|命名为|叫做?)\s*[「『\"']?([^「」『』\"'，,。；;]{1,40})", c)
        if m and not re.search(r"颜色|尺寸|高度|减面|切底|贴图", c):
            name = m.group(1).strip().strip("「」『』\"' ")
            if name:
                ops.append({"op": "mesh.rename", "params": {"title": name}})
                used_rename = True
                handled = True
        if handled:
            continue

        # 2) 贴图
        if re.search(r"贴图|贴参考图|参考图|投影|上色|用这张图|用这图|照片贴|把.*贴上|纹理", c) or (
                re.search(r"贴|纹理", c) and re.search(r"图|照片|参考", c)):
            if has_upload and not used_upload:
                ops.append({"op": "mesh.set_texture", "params": {"_use_upload": True}})
                used_upload = True
                handled = True
            elif used_upload:
                handled = True
            elif refs:
                chosen = None
                for r in refs:
                    if r and r in c:
                        chosen = r
                        break
                if chosen is None:
                    chosen = refs[0]
                ops.append({"op": "mesh.set_texture", "params": {"image_ref": chosen}})
                handled = True
            else:
                warnings.append("这个作品没有参考图；请先在对话里上传图片，或导入带参考图的作品")
                handled = True
        if handled:
            continue

        # 3) 切底
        if re.search(r"切底|切掉底|切除底|去掉底|去除底|去底|裁掉底|切掉底座|去掉底座|切底座|trim", c, re.I):
            if re.search(r"底座|底", c):
                m = re.search(r"(?:切掉|切去|切除|去掉|去除|裁掉|切)\s*(?:底部|底座|底)?\s*(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)?", c, re.I)
                if m:
                    mm = _unit_mm(m.group(0), float(m.group(1)))
                    ops.append({"op": "mesh.trim_base", "params": {"bottom_mm": mm}})
                else:
                    ops.append({"op": "mesh.trim_base", "params": {"auto": True, "fallback_mm": 6}})
                used_trim = True
                handled = True
        if handled:
            continue

        # 4) 减面
        if re.search(r"减面|简化|降面|面数|网格简化|低模|decimate", c, re.I):
            if re.search(r"一半|减半|50%|百分之五十", c):
                ops.append({"op": "mesh.decimate", "params": {"ratio": 0.5}})
                used_decimate = True
                handled = True
            else:
                m = re.search(r"(?:到|至|为|成|降到|减到)?\s*(\d+(?:\.\d+)?)\s*(万|w|k|千)?\s*(?:个)?(?:面|三角面|面片)?", c, re.I)
                pct = re.search(r"(?:减少|减|降低|降)\s*(\d+(?:\.\d+)?)\s*%", c)
                if pct:
                    r = max(0.05, min(0.95, 1 - float(pct.group(1)) / 100.0))
                    ops.append({"op": "mesh.decimate", "params": {"ratio": round(r, 3)}})
                    used_decimate = True
                    handled = True
                elif m and re.search(r"减面|简化|面数|降到|减到", c):
                    v = _parse_number(m.group(0))
                    if v is not None and v >= 200:
                        ops.append({"op": "mesh.decimate", "params": {"target_faces": int(v)}})
                        used_decimate = True
                        handled = True
            if not handled:
                ops.append({"op": "mesh.decimate", "params": {"ratio": 0.5}})
                used_decimate = True
                handled = True
        if handled:
            continue

        # 5) 材质/颜色/表面
        color = _find_color(c)
        finish = _finish_params(c)
        material_words = bool(re.search(r"颜色|改色|材质|金属|哑光|磨砂|亮面|高光|抛光|粗糙|金属度|色|涂|染|喷", c))
        if color or finish or material_words:
            if re.search(r"高光|亮面", c) and not finish:
                finish = {"roughness": 0.12, "metallic": 0.05}
            p = {}
            if color:
                p["color"] = color
            p.update(finish)
            if p:
                ops.append({"op": "mesh.set_material", "params": p})
                handled = True
        if handled:
            continue

        # 6) 尺寸/缩放
        is_scale_word = bool(re.search(r"放大|缩小|缩放|尺寸|变大|变小|高等比|等比", c))
        mm_h = re.search(r"(?:高度|高|身高)\s*(?:改成|改为|设为|调到|调成|变成|到|为|=|:|：)?\s*(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米|米|m)?", c, re.I)
        mm_w = re.search(r"(?:宽度|宽)\s*(?:改成|改为|设为|调到|调成|变成|到|为|=|:|：)?\s*(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)?", c, re.I)
        mm_d = re.search(r"(?:深度|深|厚度|厚)\s*(?:改成|改为|设为|调到|调成|变成|到|为|=|:|：)?\s*(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)?", c, re.I)
        if mm_h or mm_w or mm_d or is_scale_word:
            p: dict[str, Any] = {}
            if mm_h and not re.search(r"高光", c):
                p["height_mm"] = _unit_mm(mm_h.group(0), float(mm_h.group(1)))
            if mm_w:
                p["width_mm"] = _unit_mm(mm_w.group(0), float(mm_w.group(1)))
            if mm_d:
                p["depth_mm"] = _unit_mm(mm_d.group(0), float(mm_d.group(1)))
            if not p:
                if re.search(r"一半", c):
                    p["scale"] = 0.5
                else:
                    m = re.search(r"(?:放大|缩小|缩放|变为|变成|变)\s*(?:到|至|为|成)?\s*(\d+(?:\.\d+)?)\s*(倍|%)", c)
                    if m:
                        v = float(m.group(1))
                        if m.group(2) == "%":
                            if re.search(r"缩小到|缩小至|降到|减到|变为|变成", c):
                                p["scale"] = max(0.05, v / 100.0)
                            elif re.search(r"缩小|变小", c):
                                p["scale"] = max(0.05, 1.0 - v / 100.0)
                            else:
                                p["scale"] = 1.0 + v / 100.0
                        elif re.search(r"缩小|变小", c):
                            p["scale"] = 1.0 / v if v > 0 else 1.0
                        else:
                            p["scale"] = v
                    else:
                        m2 = re.search(r"(?:放大|缩小)\s*(\d+(?:\.\d+)?)\s*%", c)
                        if m2:
                            v = float(m2.group(1)) / 100.0
                            p["scale"] = 1.0 + v if re.search(r"放大", c) else max(0.05, 1.0 - v)
                        else:
                            warnings.append(f"没听懂尺寸要求：「{c}」；可说「高度改成 60 毫米」或「放大 1.2 倍」")
                            handled = True
            if p:
                ops.append({"op": "mesh.resize", "params": p})
                used_resize = True
                handled = True
        if handled:
            continue

        warnings.append(f"没听懂：「{c}」（P0-A 支持：尺寸/切底/减面/颜色材质/贴图/改名）")

    # 合并相邻的同类材质 op（如「改成红色，哑光」→ 一个版本）
    merged: list[dict] = []
    for op in ops:
        if merged and merged[-1]["op"] == "mesh.set_material" == op["op"]:
            merged[-1]["params"] = {**merged[-1]["params"], **op["params"]}
        else:
            merged.append(op)
    ops = merged

    if not ops:
        return {"ok": False, "ops": [], "warnings": warnings,
                "reply": warnings[0] if warnings else "没识别到可执行的修改。P0-A 支持：尺寸、切底、减面、颜色/材质、贴图、改名。"}

    return {"ok": True, "ops": ops, "warnings": warnings, "reply": ""}


def describe_ops(ops: list[dict]) -> str:
    parts = []
    for o in ops:
        op = o.get("op")
        p = o.get("params") or {}
        if op == "mesh.resize":
            if "height_mm" in p:
                parts.append(f"高度→{p['height_mm']:g}mm")
            elif "scale" in p:
                parts.append(f"缩放×{p['scale']:g}")
            else:
                parts.append("改尺寸")
        elif op == "mesh.trim_base":
            parts.append(f"切底 {p['bottom_mm']:g}mm" if "bottom_mm" in p else "自动切底")
        elif op == "mesh.decimate":
            parts.append(f"减面到 {p['target_faces']}" if "target_faces" in p else f"减面×{p.get('ratio', 0.5):g}")
        elif op == "mesh.set_material":
            seg = []
            if p.get("color"):
                seg.append(str(p["color"]))
            if p.get("metallic") is not None:
                seg.append(f"金属 {p['metallic']:.2f}")
            if p.get("roughness") is not None:
                seg.append(f"粗糙 {p['roughness']:.2f}")
            parts.append("材质 " + "/".join(seg))
        elif op == "mesh.set_texture":
            parts.append("贴图")
        elif op == "mesh.rename":
            parts.append(f"改名「{p.get('title', '')}」")
        else:
            parts.append(str(op))
    return "，".join(parts)


__all__ = ["parse_instruction", "describe_ops", "_split_clauses", "_parse_number"]

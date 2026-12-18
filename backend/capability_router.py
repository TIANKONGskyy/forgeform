# -*- coding: utf-8 -*-
"""能力路由：把对话里的一句话变成一次能力调用（2026-11-27）。

为什么单独一层
--------------
主对话走 LLM 理解需求，但「给它绑骨骼」这类指令**不需要理解**——它就是动作，
交给 LLM 反而会绕：模型可能回一句"好的，骨骼绑定通常需要…"然后什么也不做。

这一层只做一件事：识别动作词 → 从当前作品里取输入 → 调产品入口 → 登记资产。
识别不出来就返回 None，让主流程照常走 LLM。

设计原则（都是踩出来的）
------------------------
- **必须有产物才接**：没有 3D 模型时说"绑骨骼"没有意义，返回 None 让对话正常回答
- **动作词要窄**：`上色` / `贴图` / `材质` 算贴图，但 `设计一个杯子` 不算；
  `动画` 算，但 `帮我做个动画角色模型`（造新东西）不算 —— 后者含"做/设计/生成"
- **参数从话里捞**：`精修 15 步`、`贴图用快速档`、`走路动画`（动作名）
"""
from __future__ import annotations

import re

# 造新东西的词：出现就说明用户在说"生成一个新模型"，不是在改现有模型
_NEW_THING = ("生成", "做一个", "做个", "新建", "画一个", "设计一个", "从零", "再生成一个")

_MOTION_WORDS = {
    "走": "02_01.bvh", "走路": "02_01.bvh", "步行": "02_01.bvh", "散步": "02_01.bvh",
    "跑": "09_01_run.bvh", "跑步": "09_01_run.bvh", "奔跑": "09_01_run.bvh",
    "挥手": "141_16_wave_hello.bvh", "招手": "141_16_wave_hello.bvh", "打招呼": "141_16_wave_hello.bvh",
    "鞠躬": "111_02_bow.bvh",
    "站": "77_02_standing.bvh", "待机": "77_02_standing.bvh", "站立": "77_02_standing.bvh",
}

RIG_WORDS = ("绑骨骼", "绑定骨骼", "加骨骼", "骨骼", "骨架", "绑骨", "rig")
PAINT_WORDS = ("上色", "上个色", "上颜色", "涂个色", "贴图", "材质", "涂装", "pbr", "喷漆", "换皮")
REFINE_WORDS = ("精修", "提精度", "提高精度", "精度不够", "更精细", "细化模型", "加细节")
MOTION_WORDS = ("动画", "动作", "走一个", "让它走", "让它跑", "动起来", "做个动作", "挥手", "招手", "鞠躬")
SPLIT_WORDS = ("拆件", "拆成", "拆分", "分件", "拆开", "拆两", "拆三", "拆2", "拆3",
               "切成两", "切成三", "切成2", "切成3", "分解成", "拆成两", "拆成三")
PRINT_CHECK_WORDS = ("打印检查", "打印体检", "可打印性", "打印检测", "检查打印", "打印前检查", "print check")
IMAGE_EDIT_WORDS = ("抠图", "抠掉背景", "去背景", "去底", "透明底", "换背景", "换底色", "换个背景",
                    "换白底", "换浅色背景", "换个底色")
IMAGE_BG_WORDS = ("换背景", "换底色", "换个背景", "换白底", "换浅色背景", "换个底色")
UPSCALE_WORDS = ("高清放大", "超分", "放大图片", "图片放大", "高清修复", "放大到 2k", "放大到2k",
                 "放大到 4k", "放大到4k", "2k高清", "4k高清")
STICKER_WORDS = ("表情包", "贴纸包", "一套贴纸", "表情贴纸", "表情套图")
_EDIT_HINT = re.compile(
    r"(改成|改为|改到|改名为|改名|减面|面数|切掉|切底|切去|削底|放大|缩小|"
    r"高度.*(?:改成|改为|改到|调)|尺寸.*(?:改成|改为|改到|调)|毫米|厘米|"
    r"材质.*(?:改成|改为)|颜色.*(?:改成|改为))")


def _has_new_thing(text: str) -> bool:
    return any(k in text for k in _NEW_THING)


def _mesh_of(state: dict) -> str:
    """当前作品里可用的网格：优先 3D 模型，其次 STL。"""
    if not isinstance(state, dict):
        return ""
    for key in ("glb_path", "model_path", "stl_path"):
        v = state.get(key) or ""
        if v and isinstance(v, str):
            try:
                from pathlib import Path
                if Path(v).is_file():
                    return v
            except Exception:
                continue
    return ""


def _reference_image(state: dict) -> str:
    """Use the same reference fields as the project and upload workflows."""
    from pathlib import Path
    if not isinstance(state, dict):
        return ""
    for key in ("ref_upload", "selected", "ref_image", "selected_image"):
        value = state.get(key)
        if isinstance(value, str) and value and Path(value).is_file():
            return value
    return ""


_BG_NAMES = (("白", "#ffffff"), ("黑", "#101010"), ("红", "#d93a2f"), ("蓝", "#2f6fd9"),
             ("绿", "#3a9d5d"), ("灰", "#8a94a6"), ("米", "#f2ede2"), ("浅", "#f2ede2"), ("暖", "#f2ede2"))


def _parse_bg_color(text: str) -> str:
    m = re.search(r"#[0-9a-fA-F]{6}", text or "")
    if m:
        return m.group(0).lower()
    for word, color in _BG_NAMES:
        if word in (text or ""):
            return color
    return "#f2ede2"


def route(text: str, state: dict) -> dict | None:
    """返回 {"action","input","params","note"} 或 None。

    action ∈ rig / paint / refine / motion
    """
    t = (text or "").strip().lower()
    if not t:
        return None
    mesh = _mesh_of(state)
    # A new subject must never silently mutate the previous model just because
    # the description happens to mention bones, texture or animation.
    new_subject = re.search(r"(?:生成|制作|做|创建|新建|设计|画)(?:一个|一只|一款|一座|一台|个|只|款|台|座)(.{1,48})", t)
    if new_subject and not any(ref in t for ref in ("当前模型", "这个模型", "这个作品", "给它", "让它")):
        subject = new_subject.group(1)
        if not re.fullmatch(r"(?:走路|跑步|挥手|鞠躬|待机)?(?:动画|动作|贴图|骨骼)", subject):
            return None
    # 造新东西的句子不拦（"做一个会走路的机器人"）；
    # 但"做个走路动画"里的"做个"是给现有模型做动作，不能被当成造新东西
    concrete_action = any(k in t for k in _MOTION_WORDS) or any(
        k in t for k in RIG_WORDS + PAINT_WORDS + REFINE_WORDS)
    if _has_new_thing(t) and not concrete_action:
        return None

    # ⓪ 拆件 / 打印检查（2026-12-18：P0-2；"拆成两件并做打印检查"归拆件，拆件本身自带检查）
    if any(k in t for k in SPLIT_WORDS):
        if not mesh:
            return None
        parts = 3 if re.search(r"(?:三件|3\s*件|三块|3\s*块|三段|三部分|三份)", t) else 2
        axis = "z"
        if re.search(r"(?:沿|按|顺着)?\s*x\s*(?:轴|方向)|横切|左右切|水平切", t):
            axis = "x"
        elif re.search(r"(?:沿|按|顺着)?\s*y\s*(?:轴|方向)|前后切|竖切", t):
            axis = "y"
        pins = not any(k in t for k in ("不加销", "不要销", "无销", "不用销", "别加销", "no pin", "no-pin"))
        m = re.search(r"(?:间隙|公差)\s*([0-9]+(?:\.[0-9]+)?)", t)
        clearance = float(m.group(1)) if m else 0.4
        return {"action": "split", "input": mesh,
                "params": {"parts": parts, "axis": axis, "pins": pins, "clearance": clearance},
                "note": f"{parts} 件 · 沿 {axis.upper()} · {'双销+3MF' if pins else '无销'}"}
    if any(k in t for k in PRINT_CHECK_WORDS):
        if not mesh:
            return None
        return {"action": "print_check", "input": mesh, "params": {}, "note": "打印前检查"}

    # ⓪.35 表情包套图（P1；参考图 → PNG+GIF+ZIP）
    if any(k in t for k in STICKER_WORDS):
        ref = _reference_image(state)
        if not ref:
            return None
        return {"action": "sticker_pack", "input": ref, "params": {},
                "note": "表情包套图（6 PNG + 6 GIF + ZIP）"}

    # ⓪.4 高清放大（RealESRGAN ×4；别被改模的「放大」抢走——只认高清/超分/图片放大）
    _up = any(k in t for k in UPSCALE_WORDS) or bool(
        re.search(r"(?:图片|参考图|图).{0,4}放大|放大.{0,4}(?:图片|参考图)", t))
    if _up:
        ref = _reference_image(state)
        if not ref:
            return None
        max_side = 4096 if ("4k" in t or "4K" in text) else 2048
        return {"action": "image_edit", "input": ref,
                "params": {"mode": "upscale", "max_side": max_side},
                "note": f"高清放大 ×4 → {max_side}"}

    # ⓪.5 图片工坊对话版：抠图 / 换背景（局部重绘/消除需涂抹遮罩，仍在「图片工坊」里做）
    _img_bg = bool(re.search(r"换.{0,6}(?:背景|底色)", t)) or any(k in t for k in IMAGE_BG_WORDS)
    if any(k in t for k in IMAGE_EDIT_WORDS) or _img_bg:
        ref = _reference_image(state)
        if not ref:
            return None
        if _img_bg and "透明" not in t:
            bg = _parse_bg_color(text)
            return {"action": "image_edit", "input": ref,
                    "params": {"mode": "bg", "bg_color": bg}, "note": f"换背景 {bg}"}
        return {"action": "image_edit", "input": ref, "params": {"mode": "cutout"},
                "note": "抠图（透明底 PNG）"}

    # ⓪.6 改模：尺寸/切底/减面/材质/改名（复用 P0-A suite.agent 解析；贴图需上传，走「改模 · 版本」）
    if _EDIT_HINT.search(t) and mesh:
        try:
            from backend.suite.agent import describe_ops, parse_instruction
            parsed = parse_instruction(text)
            ops = [o for o in (parsed.get("ops") or []) if o.get("op") != "mesh.set_texture"]
            if parsed.get("ok") and ops:
                note = describe_ops(ops)
                if isinstance(note, (list, tuple)):
                    note = "；".join(str(x) for x in note)
                return {"action": "model_edit", "input": mesh, "params": {"ops": ops},
                        "note": str(note)[:70]}
        except Exception:
            pass

    # ① 骨骼
    if any(k in t for k in RIG_WORDS):
        if not mesh:
            return None
        tier = "riganything" if any(k in t for k in ("riganything", "语义", "手指", "角色骨")) else "template"
        return {"action": "rig", "input": mesh, "params": {"tier": tier},
                "note": "RigAnything 语义骨架" if tier == "riganything" else "模板骨架"}

    # ② 贴图
    if any(k in t for k in PAINT_WORDS):
        if not mesh:
            return None
        fast = any(k in t for k in ("快速", "预览", "快一点", "先看看"))
        ref = _reference_image(state)
        return {"action": "paint", "input": mesh,
                "params": {"fast": fast, "image": ref},
                "note": "快速档（预览）" if fast else "完整档"}

    # ③ 精修
    if any(k in t for k in REFINE_WORDS):
        if not mesh:
            return None
        m = re.search(r"(\d{1,2})\s*步", t)
        steps = int(m.group(1)) if m else 4
        ref = _reference_image(state)
        return {"action": "refine", "input": mesh,
                "params": {"steps": steps, "image": ref}, "note": f"{steps} 步"}

    # ④ 动画
    if any(k in t for k in MOTION_WORDS):
        rigged = _mesh_of({"glb_path": (state or {}).get("rigged_path")})
        if not mesh and not rigged:
            return None
        bvh = ""
        for word, name in _MOTION_WORDS.items():
            if word in t:
                bvh = name
                break
        if not bvh:
            note = "请指定走路、跑步、挥手、鞠躬或待机"
        else:
            note = bvh
        return {"action": "motion", "input": rigged or mesh,
                "params": {"bvh": bvh}, "note": note}
    return None

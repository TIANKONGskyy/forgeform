# -*- coding: utf-8 -*-
"""Agent 通道 · 动作实现（2026-12-05，M1）。

每个动作都调用**按钮背后同一个函数**，不做任何"抄近路"的深层调用：
  · 生成图片 → conv._do_generate_images(state)
  · 生成 3D → conv._do_generate_3d(state)
  · 导出 STL → conv._do_export_stl(state)
参数写入 state 的方式与 UI handler 一致（quality / image_model / model_3d）。
"""
from __future__ import annotations

from pathlib import Path

from .dispatch import action, close_menu, open_menu
from .registry import REGIONS, ArgSpec
from backend import project_manager as pm


def _save(state: dict) -> None:
    try:
        pm.save_project(state)
    except Exception:
        pass


# ── 对话（对应输入框 + 发送，UI 里一直可见）──────────────────────
@action("chat.set_requirement", region="chat", label="提交需求",
        args=(ArgSpec("text", "str", True),), elem_id="chat_input")
def set_requirement(conv, state, text=""):
    """等价于用户在输入框里写完并发送：写入需求 + 进入确认阶段。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("需求不能为空")
    state["base_prompt"] = text
    state["user_prompt"] = text
    state.setdefault("conversation", []).append({"role": "user", "content": text})
    if state.get("phase") in (None, "", "empty"):
        state["phase"] = "confirm"
    _save(state)
    return {"output": {"requirement": text, "phase": state.get("phase")}}


# ── 设置（对应画质/模型下拉，UI 里一直可见）──────────────────────
@action("settings.set_quality", region="settings", label="设置画质",
        args=(ArgSpec("quality", "enum", True, ("快速", "标准", "高质量", "极致")),),
        elem_id="quality_radio")
def set_quality(conv, state, quality="标准"):
    state["quality"] = quality
    _save(state)
    return {"output": {"quality": quality}}


@action("settings.set_model", region="settings", label="设置出图/建模模型",
        args=(ArgSpec("kind", "enum", True, ("image", "3d")),
              ArgSpec("key", "str", True)), elem_id="img_model_dd")
def set_model(conv, state, kind="image", key=""):
    if kind == "image":
        state["image_model"] = key
    else:
        state["model_3d"] = key
    _save(state)
    return {"output": {"kind": kind, "key": key}}


# ── 动作区（按钮可见性由 _buttons_for_phase 决定）────────────────
@action("actions.generate_image", region="actions", label="生成图片",
        needs_state=True, elem_id="btn_gen")
def generate_image(conv, state, progress=None):
    res = conv._do_generate_images(state, progress_cb=progress) or {}
    return {"output": res}


@action("actions.build_3d", region="actions", label="生成 3D",
        needs_state=True, elem_id="btn_model")
def build_3d(conv, state, progress=None):
    res = conv._do_generate_3d(state, progress_cb=progress) or {}
    return {"output": res}


@action("actions.export_stl", region="actions", label="导出 STL",
        needs_state=True, elem_id="btn_stl")
def export_stl(conv, state, progress=None):
    res = conv._do_export_stl(state) or {}
    return {"output": res}


# ── 只读查询（不改变状态，供 Agent "看"）────────────────────────
@action("viewer.outputs", region="viewer", label="查看当前产物")
def outputs(conv, state):
    def info(path: str) -> dict:
        p = Path(path) if path else None
        if not p or not p.is_file():
            return {}
        return {"path": str(p), "bytes": p.stat().st_size}
    return {"output": {"selected": info(state.get("selected", "")),
                       "glb": info(state.get("glb_path", "")),
                       "stl": info(state.get("stl_path", ""))}}


@action("library.list", region="library", label="列出作品库",
        requires_open=("library",), elem_id="asset_pick")
def library_list(conv, state):
    from backend import asset_ui
    images, models = asset_ui.visual_assets()
    return {"output": {"images": [p for p, _ in images][:20],
                       "models": [p for p, _ in models][:20]}}


# ── 二级菜单（必须先展开才能调里面的动作）──────────────
@action("menu.open", region="chat", label="展开菜单",
        args=(ArgSpec("region", "enum", True, tuple(REGIONS.keys())),), elem_id="menu")
def menu_open(conv, state, region=""):
    return {"output": open_menu(region)}


@action("menu.close", region="chat", label="收起菜单",
        args=(ArgSpec("region", "enum", True, tuple(REGIONS.keys())),), elem_id="menu")
def menu_close(conv, state, region=""):
    return {"output": close_menu(region)}


@action("library.select", region="library", label="选中候选图",
        args=(ArgSpec("path", "str", True),), requires_open=("library",), elem_id="asset_pick")
def library_select(conv, state, path=""):
    """等价于在作品库里点一张图：写入 selected 并进入选图阶段。"""
    from pathlib import Path as _P
    p_ = _P(path)
    if not p_.is_file():
        raise ValueError(f"文件不存在：{path}")
    state["selected"] = str(p_)
    if state.get("phase") in (None, "", "empty"):
        state["phase"] = "selecting"
    _save(state)
    return {"output": {"selected": str(p_), "phase": state.get("phase")}}

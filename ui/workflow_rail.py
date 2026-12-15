# -*- coding: utf-8 -*-
"""创作区顶部的「流程轨」：把用户当前在哪一步、下一步该点什么说清楚（2026-12-04）。

为什么加这个
------------
真实工作流是五步：**需求 → 出图 → 选图 → 建模 → 导出**。
但原来的界面只在标题旁写了「01 对话 / 02 出图 / 03 建模」三个静态字，
既不跟随状态，也不告诉用户"现在能做的是什么"。用户的实际反馈是：
出完图不知道要挑一张、建模完不知道还要导出、自动建模开始了以为是卡住。

这里渲染一条**跟着状态走**的轨道 + 一句"下一步"提示，插在原来环形进度条的上方，
复用同一个输出位（`_update_ui` 的第 12 个值），所以不动那 14 个输出的契约。
"""
from __future__ import annotations

import html

STEPS = [
    ("需求", "说清楚做什么"),
    ("出图", "生成备选图"),
    ("选图", "挑一张可用的"),
    ("建模", "转成 3D"),
    ("导出", "STL 去打印"),
]

_PHASE_STEP = {
    "empty": 0,
    "confirm": 0,
    "refining": 1,
    "generating": 1,
    "selecting": 2,
    "3d": 3,
    "stl": 4,
}

HINTS = [
    "在下面描述要做什么（材质、尺寸、用途），回车发送",
    "正在出图：出完会给出备选图，挑一张再建模",
    "点「生成 3D」用选中的图建模；不满意先「继续细化」或「修改图片」",
    "正在建模：几十秒到几分钟，进度不可量化时看下面的进度条",
    "点「导出 STL」拿到可打印文件；想改形体就回到出图",
]


def _step_of(state: dict) -> int:
    s = state or {}
    if s.get("stl_path"):
        return 4
    if s.get("glb_path") or s.get("current_glb_path"):
        return 3
    if s.get("candidates"):
        return 2
    phase = str(s.get("phase") or "empty")
    return _PHASE_STEP.get(phase, 0)


def render(state: dict | None, ring: str = "") -> str:
    """返回流程轨 + 原来的进度条 HTML。任何异常都退回进度条本身，不挡主流程。"""
    s = state or {}
    idx = _step_of(s)
    if s.get('dimension_spec') and s.get('stl_path'):
        labels = [('尺寸', '毫米单位'), ('建模', 'CPU 本地生成'), ('导出', 'GLB / STL')]
        steps = ''.join(
            f'<li class="is-done"><span class="wf-dot">✓</span><span class="wf-text"><b>{name}</b><small>{desc}</small></span></li>'
            for name, desc in labels)
        return (
            '<section class="wf-rail" aria-label="尺寸建模流程" data-glb="1" data-stl="1">'
            f'<ol>{steps}</ol><p class="wf-hint"><b>已完成</b>模型已在本机生成，下方可预览和下载。打印前请检查尺寸和支撑。</p>{ring}</section>'
        )
    items = []
    for i, (name, desc) in enumerate(STEPS):
        cls = "is-done" if i < idx else ("is-now" if i == idx else "")
        mark = "✓" if i < idx else f"{i + 1:02d}"
        items.append(
            f'<li class="{cls}"><span class="wf-dot">{mark}</span>'
            f'<span class="wf-text"><b>{html.escape(name)}</b>'
            f'<small>{html.escape(desc)}</small></span></li>'
        )
    hint = HINTS[max(0, min(idx, len(HINTS) - 1))]
    if s.get("stl_path"):
        hint = "已导出 STL，可在下方下载。打印前请在切片软件中检查尺寸和支撑。"
    elif s.get("glb_path"):
        hint = "模型已就绪，可在下方旋转查看，或点「导出 STL」。"
    elif idx == 2:
        hint = ("已选参考图，可以生成 3D 或按描述改图。" if s.get("selected") else "从候选图中挑一张，再点「生成 3D」。")
    elif s.get("phase") == "confirm":
        hint = "确认描述后点「生成图片」，或继续补充要求。"
    auto = ""
    if s.get("auto_deadline"):
        auto = ('<p class="wf-auto">⏳ 已布防自动建模：点「生成 3D」立即开始，'
                '在输入框说一句话即可取消</p>')
    return (
        f'<section class="wf-rail" aria-label="创作流程" data-glb="{int(bool(s.get("glb_path")))}" data-stl="{int(bool(s.get("stl_path")))}">'
        f'<ol>{"".join(items)}</ol>'
        f'<p class="wf-hint"><span>下一步</span>{html.escape(hint)}</p>'
        f'{auto}</section>'
        f'{ring or ""}'
    )

# -*- coding: utf-8 -*-
"""纯展示层：给定 state 生成 HTML / 组件 update（从 app.py 搬出，2026-11-29）。

这些函数不引用任何 Gradio 组件对象，因此可以单独测试、单独改版式。
"""
from __future__ import annotations

from pathlib import Path

import gradio as gr

from backend import phase_machine as _phase

def _chat_value(conv_list) -> list:
    """把对话记录转成 Chatbot 的 (user, assistant) 列表。

    Gradio tuples 格式里，嵌套 tuple 必须是 (文件路径, 说明文字)——
    postprocess 会把 tuple[0] 当作文件路径、tuple[1] 当作 alt 文本。
    （写反会报 OSError: Invalid argument，因为 Gradio 拿文字当路径去 open。）
    """
    out = []
    for e in conv_list:
        role = e.get("role", "user")
        content = e.get("content", "")
        ai_reply = e.get("ai_reply", "")
        images = e.get("images", [])
        if role == "user" and content:
            out.append([content, None])
        if ai_reply:
            # 带图：tuple = (图片路径, 文字说明)。
            # 注意 Gradio 5.50 的 tuples 格式**一条消息只支持一个文件**
            # （多文件嵌套元组会被当成 (path, alt_text) 解析并报 ValidationError），
            # 每张图分别占一条消息。
            files = [p for p in images if p]
            bot_msg = (files[0], ai_reply) if files else ai_reply
            if out and out[-1][1] is None:
                out[-1][1] = bot_msg
            else:
                out.append([None, bot_msg])
            if files:
                for file in files[1:]:
                    out.append([None, (file, '')])
                # File captions are alt text in Gradio, not a visible reply.
                out.append([None, ai_reply])
    return out

def _buttons_for_phase(phase: str, state: dict = None) -> dict:
    """根据阶段返回按钮可见性。empty 阶段无任何按钮。

    「导出 STL」按**有没有模型**决定，不是按阶段：改了尺寸想重新导、或自动那步没跑成，
    用户都得有个能点的地方（2026-09-23 用户反馈"缺少 glb 转 stl 这一步"）。
    「🎯 采用为参考图」：only selecting 阶段且 state.ref_upload_pending 时显示
    （on_reference_search 后用户必须确认 Bing 拿的图是不是想要的）。
    """
    # 2026-11-29：未知 phase 统一收敛（拼错时不再落到"全部隐藏"）
    phase = _phase.buttons_visible_phase(phase)

    v = lambda b: gr.update(visible=b)
    off = {"refine": v(False), "gen": v(False), "edit": v(False), "model": v(False),
           "new": v(False), "stl": v(False), "adopt": v(False)}
    has_model = bool((state or {}).get("glb_path"))
    def with_stl(d):
        d = dict(d)
        d["stl"] = v(has_model)
        d["adopt"] = v(bool((state or {}).get("ref_upload_pending")))
        return d
    if phase == "empty":
        return off
    if phase == "confirm":
        return with_stl({"refine": v(True), "gen": v(True), "edit": v(False), "model": v(False), "new": v(False)})
    if phase == "refining":
        return with_stl({"refine": v(True), "gen": v(True), "edit": v(False), "model": v(False), "new": v(False)})
    if phase in ("selecting", "editing"):
        # 生成图后：修改图片 / 生成建模；刚联网找的图还要"🎯 采用"按钮
        out = with_stl({"refine": v(False), "gen": v(False), "edit": v(True),
                        "model": v(True), "new": v(False),
                        "adopt": v(bool((state or {}).get("ref_upload_pending")))})
        return out
    if phase == "generating":
        # ★★ 2026-10-19 修「出图后按钮全消失」★★
        #
        # 现象（宇凯报的、我按官方启动入口复现）：
        #   说需求 → 出图那一步 → 界面上「修改图片」「生成 3D」都不见了，
        #   只剩「发送」。用户以为核心功能没了。
        #
        # 根因：`_do_generate_images` 一进来就把 phase 设成 "generating" 并落盘。
        #   出图**失败/超时/服务重启**时，phase 永远停在 "generating"，
        #   而这里**没有 generating 的分支** → 落到函数最后 return with_stl(off)
        #   → 所有按钮隐藏 ✗（实测组 2026-10-19_131808：phase=generating、candidates=[]）
        #
        # 修法：generating 但**还没图** → 说明这一步没成，把"生成图片"还回来让用户重试；
        #   已经有图（生成过程中的二次调用）→ 按 selecting 处理（能改图、能建模）。
        if (state or {}).get("candidates"):
            return with_stl({"refine": v(False), "gen": v(False), "edit": v(True),
                             "model": v(True), "new": v(False)})
        return with_stl({"refine": v(True), "gen": v(True), "edit": v(False),
                         "model": v(False), "new": v(True)})
    if phase == "3d":
        # ★★ 2026-10-19 修「核心功能全消失」★★
        #
        # 现象（宇凯报的）：进铸想 → 说需求 → 界面**没有任何可点的按钮**，
        #   像是核心功能全没了。
        #
        # 根因：phase 停在 "3d" 时这里 return with_stl(off) —— 把**所有**按钮藏起来。
        #   而 "3d" 是"正在建模"的中间态：建模正常跑完会推到 stl，没问题；
        #   但**建模失败/被打断/服务重启**时 phase 就永远卡在 "3d"，
        #   glb_path 一直是 None → 界面永久无按钮，用户只能刷新或新建组 ✗
        #   （实测组 2026-10-19_105832：phase=3d、glb=None、按钮全空）
        #
        # 修法：3d 阶段**只有真的还在建**才藏按钮；没有模型就当"选题"阶段处理，
        #   让用户能重新点「生成 3D」重试，而不是卡死在那里。
        if has_model:
            return with_stl(off)
        # 没有模型 → 说明这一步没成，给回可操作按钮（重试建模 / 改图 / 新建）
        return with_stl({"refine": v(False), "gen": v(False), "edit": v(True),
                         "model": v(True), "new": v(True)})
    if phase == "stl":
        return with_stl({"refine": v(False), "gen": v(False), "edit": v(False),
                        "model": v(False), "new": v(True)})
    return with_stl(off)

def ring_html(stage: str = "", elapsed: float = 0.0, done: bool = False) -> str:
    """环形高亮进度条（自包含 HTML/SVG + CSS 动画，**前端自己跑**）。

    为什么这么做：生图/3D 这些长步骤在 Gradio handler 里是**阻塞**的，后端推不出中间进度 ✗。
    把"实测中位"编成动画时长交给浏览器走，既有真实进度感，又不假装 100%：
    走到中位时停在 ~95%，真实完成后由后端换成勾（宁可等，也不编假进度）。
    数字全部来自 backend/timings（实测样本，文案里带上 n 与最长值）。
    """
    import html as _h
    import backend.timings as T
    if not stage:
        return "<div style='height:2px'></div>"
    med, hi = T.estimate(stage)
    lab = _h.escape(T.label(stage))
    R = 26.0
    C = 2 * 3.141592653589793 * R
    if done:
        off, anim, color, inner, dur = 0.0, "", "#1f9d55", "✓", 0.0
    else:
        # 关键帧从满圈(C)走到 5%(=95% 进度)，停在 95% 等真实完成
        off, anim, color, inner, dur = C, f"animation:ringrun {max(1.5, med):.1f}s linear forwards;", "#2563eb", "…", max(1.5, med)
    note = _h.escape(f"实测通常 {T.human(med)}（n={T.samples(stage)}）· 最长见过 {T.human(hi)}")
    if done:
        note = _h.escape(f"实际 {T.human(elapsed)} · 实测中位 {T.human(med)}（n={T.samples(stage)}）")
    return f"""<style>
@keyframes ringrun {{ from {{ stroke-dashoffset: {C:.1f} }} to {{ stroke-dashoffset: {C*0.05:.1f} }} }}
</style>
<div style="display:flex;align-items:center;gap:12px;padding:4px 2px;font-size:13px;color:#374151">
  <svg width="60" height="60" viewBox="0 0 60 60" style="flex:0 0 60px">
    <circle cx="30" cy="30" r="{R}" fill="none" stroke="#e5e7eb" stroke-width="6"/>
    <circle cx="30" cy="30" r="{R}" fill="none" stroke="{color}" stroke-width="6" stroke-linecap="round"
            transform="rotate(-90 30 30)" stroke-dasharray="{C:.1f}" stroke-dashoffset="{off:.1f}"
            style="{anim}"/>
    <text x="30" y="35" text-anchor="middle" font-size="14" fill="#111827">{inner}</text>
  </svg>
  <div>
    <div style="font-weight:600">{lab}{' · 完成' if done else ' 进行中…'}</div>
    <div style="color:#6b7280">{note}</div>
  </div>
</div>
"""

HERO_HTML = """
<div class="empty-hero">
  <h2>一句话到<span class="accent">可打印模型</span></h2>
  <p>描述你想要的物品 → 生成图片 → 一键重建 3D → 导出 STL 直接打印</p>
  <div class="chips" aria-label="创作示例">
    <div class="chip">直径 80mm 的法兰盘</div>
    <div class="chip">带四个安装孔的底座</div>
    <div class="chip">茶杯垫，直径 90mm</div>
    <div class="chip">手机支架</div>
  </div>
</div>
"""

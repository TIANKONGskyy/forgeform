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
    off = {"refine": v(False), "gen": v(True), "edit": v(False), "model": v(False),
           "new": v(False), "stl": v(False), "adopt": v(False)}
    has_model = bool((state or {}).get("glb_path"))
    def with_stl(d):
        d = dict(d)
        d["gen"] = v(True)
        d["model"] = v(bool((state or {}).get("selected") or (state or {}).get("ref_upload")
                            or (state or {}).get("candidates") or has_model))
        d["stl"] = v(has_model)
        d["adopt"] = v(bool((state or {}).get("ref_upload_pending")))
        return d
    if phase == "empty":
        return off
    if phase in ("confirm", "refining"):
        # 需求已明确、还没有图：主操作是出图；「补充要求」只是微调，不该跟出图抢位置。
        return with_stl({"refine": v(True), "gen": v(True), "edit": v(False),
                         "model": v(False), "new": v(False)})
    if phase in ("selecting", "editing"):
        # 有了候选图：主操作是建模；同时必须能**再来一版**（原来只有改图，想换构图只能重说需求）。
        out = with_stl({"refine": v(False), "gen": v(True), "edit": v(True),
                        "model": v(True), "new": v(False),
                        "adopt": v(bool((state or {}).get("ref_upload_pending")))})
        return out
    if phase == "generating":
        if (state or {}).get("candidates"):
            return with_stl({"refine": v(False), "gen": v(True), "edit": v(True),
                             "model": v(True), "new": v(False)})
        return with_stl({"refine": v(True), "gen": v(True), "edit": v(False),
                         "model": v(False), "new": v(False)})
    if phase == "3d":
        if has_model:
            # ★ 2026-12-04：模型出来了不是终点。原来这里把按钮全藏掉，
            #   用户想"换一版""按描述改图""重新建模"都没入口，只能新建作品重来。
            return with_stl({"refine": v(False), "gen": v(True), "edit": v(True),
                             "model": v(True), "new": v(True)})
        return with_stl({"refine": v(False), "gen": v(True), "edit": v(True),
                         "model": v(True), "new": v(True)})
    if phase == "stl":
        # 导出之后同样要能回退：改图/重新建模/新建，而不是只能干看着文件卡片。
        return with_stl({"refine": v(False), "gen": v(True), "edit": v(True),
                         "model": v(True), "new": v(True)})
    return with_stl(off)

def ring_html(stage: str = "", elapsed: float = 0.0, done: bool = False, *, started_at: float | None = None, model_key: str = "") -> str:
    """展示真实耗时；未知进度使用流动光带，不把估算伪装成百分比。"""
    import html
    import time
    import backend.timings as T
    if not stage:
        return "<div style='height:2px'></div>"
    model_required = stage.startswith(("image", "3d_", "qwen21"))
    med, _ = T.estimate(stage, model_key) if model_key or not model_required else (0, 0)
    label = html.escape(T.label(stage))
    samples = T.samples(stage, model_key) if model_key or not model_required else 0
    source = "本机历史参考"
    estimate = (f"{source} {T.human(med)}（{samples} 次）" if samples
                else "暂无耗时样本")
    if done:
        return f'''<section class="forge-progress is-done" role="status" aria-label="{label}已结束">
  <div class="forge-progress-mark" aria-hidden="true">铸</div>
  <div class="forge-progress-content"><div class="forge-progress-top"><strong>{label} · 已结束</strong>
    <span class="forge-progress-time">实际耗时 {html.escape(T.human(max(0, elapsed)))}</span></div>
    <div class="forge-progress-track is-done" aria-hidden="true"><i></i></div>
    <small>{html.escape(estimate)} · 请查看结果确认是否成功</small></div></section>'''
    start = int((time.time() if started_at is None else started_at) * 1000)
    return f'''<section class="forge-progress" role="status" aria-label="{label}进行中">
  <div class="forge-progress-mark" aria-hidden="true">铸</div>
  <div class="forge-progress-content"><div class="forge-progress-top"><strong>{label} · 正在铸造</strong>
    <span class="forge-progress-time">已运行 <time data-forge-start="{start}">00:00</time></span></div>
    <div class="forge-progress-track" role="progressbar" aria-label="{label}进行中，具体进度未知"><i></i></div>
    <small>{html.escape(estimate)} · 正在处理，进度暂不可量化</small></div></section>'''

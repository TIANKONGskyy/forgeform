# -*- coding: utf-8 -*-
"""按钮处理（从 app.py 搬出，2026-11-29）。

六个入口：继续细化 / 生成图片 / 生成 3D / 导出 STL / 修改图片 / 新建作品。
统一签名 `(state, D)`，D 里是 conv 与 UI 更新函数 —— 不读全局，可单独测。
"""
from __future__ import annotations

import time

from backend import project_manager as pm

from .pure import ring_html


def _busy_note(action: str) -> str:
    """显卡正被别的重活占着时，给一句人话，而不是让用户等到深处报错。

    2026-12-09 现场：出图 5 秒后自动建模已经开跑（autopilot），用户又手动点「生成建模」，
    报的是 `3D 建模失败：显卡正被「mesh」占用，请等待当前任务结束` —— 看上去就是"建模用不了"。
    实际上模型正在生成，等十几秒就好。这里在入口先挡住，并把"为什么"说清楚。
    """
    try:
        from backend import gpu_guard
        st = gpu_guard.status()
    except Exception:
        return ""
    kind = st.get("holder")
    if not kind:
        return ""
    label = {"mesh": "3D 建模", "image": "出图", "multiview": "多视图",
             "paint": "贴图", "rig": "绑骨骼", "motion": "动作"}.get(kind, kind)
    return (f"显卡正在跑「{label}」（已 {st.get('busy_s', 0):.0f} 秒），"
            f"等它出结果再点「{action}」。刚出图后会自动建模一次，那几秒点「生成建模」也会被挡。")


def on_btn_refine(state: dict, D):
    """继续细化要求（2026-09-25 修：同步函数 → generator，否则 Gradio 不响应）"""
    if state is None:
        state = {}
    result = D.conv.handle_user_input("继续细化要求")
    state = result.get("project", state)
    yield state, *D._update_ui(state)

def on_btn_generate(state: dict, D):
    """生图（流式 generator：先显示进度，再显示结果）。

    文案与进度环的数字都来自 backend/timings 的**实测中位**（不再是拍脑袋的"20-40 秒"）。
    """
    if not (state or {}).get("base_prompt") and not (state or {}).get("user_prompt"):
        yield state, *D._update_ui_with_note(state or {}, "请先在对话中描述想要生成的图片。")
        return
    _busy = _busy_note("生成图片")
    if _busy:
        yield state, *D._update_ui_with_note(state or {}, _busy)
        return
    import backend.timings as T
    state["phase"] = "generating"
    from backend.conversation import _pick_image_model
    image_model = _pick_image_model(state)
    med, _ = T.estimate('image_512', image_model)
    estimate = f"本机历史中位 {T.human(med)}" if med else "本机此模型暂无耗时记录"
    D.conv._append_conversation(state, "assistant", "", f"🎨 正在生成图片（512 预览）…{estimate}")
    t0 = time.time()
    yield state, *D._update_ui(state, ring=ring_html("image_512", model_key=image_model))

    # 真正生成（阻塞十几秒）
    if getattr(D, "progress", None):
        def report(step, total=None):
            if total:
                D.progress((min(step, total), total), desc=f"图片采样 {min(step, total)}/{total} 步（随后处理产物）")
        result = D.agent_dispatch("actions.generate_image", progress=report,
                                  actor="human", ctx=(D.conv, state))["output"]
    else:
        result = D.agent_dispatch("actions.generate_image", actor="human",
                                  ctx=(D.conv, state))["output"]
    el = time.time() - t0
    yield result["project"], *D._update_ui(result["project"], ring=ring_html("image_512", el, done=True, model_key=image_model))

def on_btn_model(state: dict, D):
    """生成建模（流式 generator：先显示进度，再显示结果）"""
    from pathlib import Path
    image = (state or {}).get("selected") or (state or {}).get("ref_upload") or ""
    # ★ 2026-12-08：出了多张候选但还没选 → 不许建模。
    #   用户的要求是"出图片后手动选择图片然后再建模"；自动拿第一张等于替他赌运气
    #   （6 GB 档 SD1.5 只有约 2/3 的图能过白底闸，选错就是白烧一轮建模时间）。
    if not image or not Path(image).is_file():
        cands = [c for c in ((state or {}).get("candidates") or []) if c]
        if len(cands) > 1:
            yield state, *D._update_ui_with_note(
                state or {},
                f"上面有 {len(cands)} 张候选图，**先点一张**要用的，再点「生成建模」。")
            return
        yield state, *D._update_ui_with_note(state or {}, "请先生成图片或添加参考图，再开始建模。")
        return
    _busy = _busy_note("生成建模")
    if _busy:
        yield state, *D._update_ui_with_note(state or {}, _busy)
        return
    # 用户自己按了建模 → 撤掉「自动继续」布防，否则心跳到点会再跑一次（双跑 = 白烧 GPU）
    D.conv.cancel_autopilot(state, "用户手动点了生成建模")
    import backend.timings as T
    state["phase"] = "3d"
    _td_key = state.get("model_3d") or D._default_3d_model()
    _q = (state.get("auto_params") or {}).get("quality_3d") or "高质量"
    _stage = T.stage_for_3d(_td_key or "hunyuan21", _q)
    med, _ = T.estimate(_stage, _td_key)
    estimate = f"本机历史中位 {T.human(med)}" if med else "本机此模型暂无耗时记录"
    D.conv._append_conversation(state, "assistant", "", f"🧊 正在 3D 建模（{_td_key}，{_q}）…{estimate}")
    t0 = time.time()
    yield state, *D._update_ui(state, ring=ring_html(_stage, model_key=_td_key))

    if getattr(D, "progress", None):
        def report(step, total=None):
            if total:
                D.progress((min(step, total), total), desc=f"建模采样 {min(step, total)}/{total} 步（随后处理产物）")
        result = D.agent_dispatch("actions.build_3d", progress=report,
                                  actor="human", ctx=(D.conv, state))["output"]
    else:
        result = D.agent_dispatch("actions.build_3d", actor="human",
                                  ctx=(D.conv, state))["output"]
    el = time.time() - t0
    # 建模后 state 仍留在**本组**（轮转推迟到下一条消息，见 rotate_if_finished），
    # 用 result["glb"] 把刚建好的模型交给查看器
    yield result["project"], *D._update_ui(result["project"], result.get("glb"),
                                        ring=ring_html(_stage, el, done=True, model_key=_td_key))

def on_btn_export_stl(state: dict, D):
    """导出 STL（generator）：把当前 GLB 转成可打印的 STL。

    2026-09-23 用户反馈"缺少 glb 转 stl 这一步"：以前只有两个入口 ——
    建模成功后自动导一次、或让 agent 从对话里判断 export_stl。
    两者都不成时（自动那步失败 / 改了尺寸想重导），界面上没有任何地方能点。

    2026-09-23 二次反馈"点了没转"：其实**每次都在 0.25 秒内转好了**（日志实证），
    但界面只回一句"已导出"、**不给文件在哪、也不给下载** ✗ → 用户拿不到东西 = 等于没转。
    所以这次：实测估算（2s，不再是乱写的"20-40 秒"）+ 进度环 + 文件路径 + **下载卡片**。
    """
    import backend.timings as T
    if not (state or {}).get("glb_path"):
        yield state, *D._update_ui_with_note(state, "还没有 3D 模型，先生成建模再导 STL。")
        return
    t0 = time.time()
    med, hi = T.estimate("stl")
    yield (state, *D._update_ui_with_note(
        state,
        "📦 正在把 GLB 转成 STL（水密化 + 按尺寸缩放）…" +
        (f"本机历史中位 {T.human(med)}" if med else "本机暂无耗时记录"),
        ring=ring_html("stl")))
    result = D.agent_dispatch("actions.export_stl", actor="human",
                              ctx=(D.conv, state))["output"]
    prj = result["project"]
    el = time.time() - t0
    stl = result.get("stl_path") or prj.get("stl_path") or ""
    # 注意按钮类的 yield 形状是 (state, chat, hero, …) —— state **在最前**（接线是
    # outputs=[state] + ui_outputs）。on_submit 那种 ("", state, …) 的形状在这里会把 "" 写进 state。
    reply = (result.get("reply") or "").strip() or f"STL 已导出（{T.human(el)}）"
    # 文件卡片不用在这里单独返回：state["stl_path"] 已写好，D._update_ui 会按它显示卡片
    if not result.get("reply") and not result.get("stl_path"):
        reply = "STL 导出未返回文件，请检查模型后重试。"
    if not prj.get("path"):
        yield (prj, *D._update_ui_with_note(prj, reply, ring=ring_html("stl", el, done=True)))
        return
    if not prj.get("conversation") or prj["conversation"][-1].get("ai_reply") != reply:
        D.conv._append_conversation(prj, "assistant", "", reply)
        if prj.get("path"):
            pm.save_project(prj)
    yield (prj, *D._update_ui(prj, ring=ring_html("stl", el, done=True)))

def on_btn_edit(state: dict, D):
    """修改图片（2026-09-25 修：同步函数 → generator，否则 Gradio 不响应）"""
    if state is None:
        state = {}
    result = D.conv.handle_user_input("修改图片")
    state = result.get("project", state)
    yield state, *D._update_ui(state)

def on_btn_new(state: dict, D):
    """新建对话组（generator：必须 yield 才能让 Gradio 拿到 state + UI 元组）。

    2026-09-25 修：之前是同步函数 `return result["project"]`，Gradio 看签名发现
    无 *args **kwargs 且只 1 个 dict 参数 → 它把 inputs/outputs 都吞了 → 实际 API
    `parameters=[] returns=[]`，点按钮什么也没发生（用户报"卡住没新建"）。
    改成 generator yield (state, *14 UI) → outputs=[state] + ui_outputs 一次性接住。
    """
    if state is None:
        state = {}
    # 换组了 → 旧组的「自动继续」布防作废（否则心跳会在新组里替他建模）
    D.conv.cancel_autopilot(state, "用户新建了对话组")
    result = D.conv._do_new_project()
    state = result["project"]
    # 新组欢迎气泡
    if result.get("reply"):
        D.conv._append_conversation(state, "assistant", "", result["reply"])
        pm.save_project(state)
    yield state, *D._update_ui_with_note(state, "🆕 新对话组已创建 → 输入想做什么")

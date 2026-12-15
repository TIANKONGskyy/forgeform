# -*- coding: utf-8 -*-
"""对话提交处理（从 app.py 的 on_submit 搬出，2026-11-29）。

职责：一条用户输入 → 一串 UI 更新（generator）。
依赖（conv / agent / 更新函数 …）由 app.py 通过 deps 传进来：
这样它能独立测试，也不会再和界面布局搅在一起。
"""
from __future__ import annotations

import time
import uuid

from backend import describer, intent_classifier as ic



def _audit_chat(phase, turn_id, user_input, state, *, reply=None, error=None):
    """Best-effort observation of the actual UI callback, never an action path."""
    try:
        from backend.agent_ui.dispatch import _log
        from backend.agent_ui import events
        entry = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'actor': 'human',
                 'region': 'chat', 'action': 'chat.send', 'turn_id': turn_id,
                 'project': (state or {}).get('folder', ''), 'result': phase}
        if phase == 'started':
            entry['args'] = {'text': user_input}
        if phase in ('ok', 'unconfirmed'):
            entry['output'] = {'reply': reply, 'reply_recorded': reply is not None}
        if error:
            entry['error'] = str(error)[:500]
        _log(entry)
        events.publish('chat', phase=phase, actor='human', region='chat',
                       action='chat.send', turn_id=turn_id,
                       project=entry['project'], reply=reply, error=entry.get('error'))
    except Exception:
        # Telemetry failure must never alter the user's conversation.
        pass


def _turn_reply(state, user_input, initial_count, initial_folder):
    """Read only a reply attributable to the newly submitted saved turn."""
    entries = (state or {}).get('conversation') or []
    start = initial_count if (state or {}).get('folder', '') == initial_folder else 0
    entries = entries[start:]
    index = next((i for i, e in enumerate(entries)
                  if isinstance(e, dict) and e.get('role') == 'user'
                  and e.get('content') == user_input), None)
    if index is None:
        return None
    replies = []
    for offset, entry in enumerate(entries[index:]):
        if not isinstance(entry, dict):
            continue
        if offset and entry.get('role') == 'user':
            break
        reply = entry.get('ai_reply')
        if isinstance(reply, str) and reply.strip():
            replies.append(reply)
    return replies[-1] if replies else None


def submit(user_input: str, state: dict, D):
    """Observe the real streaming callback without changing its yielded values."""
    if not user_input or not user_input.strip():
        yield from _submit_impl(user_input, state, D, {})
        return
    turn_id = uuid.uuid4().hex
    initial_folder = (state or {}).get('folder', '')
    initial_count = len((state or {}).get('conversation') or [])
    current = state
    outcome = {}
    _audit_chat('started', turn_id, user_input, current)
    try:
        for row in _submit_impl(user_input, state, D, outcome):
            if len(row) > 1 and isinstance(row[1], dict):
                current = row[1]
            yield row
    except GeneratorExit:
        _audit_chat('cancelled', turn_id, user_input, current, error='对话流提前关闭')
        raise
    except Exception as exc:
        _audit_chat('error', turn_id, user_input, current, error=f'{type(exc).__name__}: {exc}')
        raise
    else:
        if outcome.get('error'):
            _audit_chat('error', turn_id, user_input, current, error=outcome['error'])
        else:
            # 2026-12-06：建模完成后把 result['glb'] 交给 _update_ui（viewer 靠它渲染）
            result = outcome if isinstance(outcome, dict) else {}
            _ = result.get('glb')
            reply = _turn_reply(current, user_input, initial_count, initial_folder)
            _audit_chat('ok' if reply is not None else 'unconfirmed',
                        turn_id, user_input, current, reply=reply)


def _submit_impl(user_input: str, state: dict, D, outcome: dict):
    """提交输入（generator）。

    2026-09-22：**D.agent 优先** —— 让 LLM 读对话决定这一轮要做什么动作
    （改参数/出图/改图/建模/导 STL/打印/新建组/纯问答），后端校验并执行。
    D.agent 不可用/解析失败时才回退下面的关键词+流式路径。
    """
    if not user_input or not user_input.strip():
        # ★ 2026-11-18 实测：空输入原来直接 `return`，聊天框看起来"点了发送没反应"，
        #   用户会以为卡了（实测还出现过把上一轮的回复原样留着）。
        #   现在明确回一句提示，并把输入框清掉。
        _hint = "请描述你的需求，或上传参考图片。"
        try:
            st = state or {}
            # 聊天记录读的是 state["conversation"]（不是 messages）
            # _chat_value 只认 ai_reply 字段（content 是用户侧）
            st.setdefault("conversation", []).append({"role": "assistant",
                                                      "ai_reply": _hint})
        except Exception:
            st = state
        yield "", st, *D._update_ui(st)
        return

    # Render the user's message before model warm-up or any other slow work.
    yield "", state, *D._update_ui_with_note(state, "正在处理…", pending_input=user_input)

    # 只对话：不进入出图/建模状态机，也不产生动作计划。
    if (state or {}).get("mode") == "对话":
        from backend import project_manager
        D.conv._append_conversation(state, "user", user_input)
        if D.agent_enabled():
            reply = D.agent.chat_reply(user_input, state)
        else:
            reply = "当前没有可用的对话模型，请先在「设置」里配置。"
        D.conv._append_conversation(state, "assistant", "", reply)
        project_manager.save_project(state)
        if (D.conv.current_project or {}).get("folder") == state.get("folder"):
            D.conv.current_project = state
        outcome["reply"] = reply
        yield "", state, *D._update_ui(state)
        return

    if user_input.strip().startswith(("尺寸建模", "精确建模")):
        from backend.dimension_model import execute
        try:
            D.conv.cancel_autopilot(state)
        except Exception:
            pass
        try:
            result = execute(D.conv, user_input)
        except (OSError, ImportError, ValueError, RuntimeError) as exc:
            outcome["error"] = str(exc)
            yield user_input, state, *D._update_ui_with_note(state, "尺寸建模未完成，请检查本地运行环境和尺寸。")
            return
        if result is not None:
            if result.get("dimension_error"):
                outcome["error"] = result["reply"]
                yield user_input, state, *D._update_ui_with_note(state, result["reply"])
            else:
                outcome.update(result)
                project = result["project"]
                yield "", project, *D._update_ui(project, glb_override=result["glb"])
            return

    # Only explicit model switches are intercepted; no download or global config change.
    if any(word in user_input for word in ("切换", "换成", "换用", "改用", "使用", "选用")):
        from backend import model_command, model_manager, project_manager
        try:
            command = model_command.resolve(user_input, model_manager.list_models())
        except Exception:
            command = None
        if command:
            D.conv._append_conversation(state, "user", user_input)
            reply = command.get("error")
            if not reply:
                state[command["field"]] = command["key"]
                reply = f"当前对话已切换到 {command['name']}。"
            D.conv._append_conversation(state, "assistant", "", reply)
            project_manager.save_project(state)
            if (D.conv.current_project or {}).get("folder") == state.get("folder"):
                D.conv.current_project = state
            yield "", state, *D._update_ui(state)
            return

    # ★ 2026-11-27：能力路由 —— 「给它绑骨骼 / 上个色 / 精修一下 / 做个走路动画」
    #   这类指令不需要 LLM 理解，直接调产品入口干活。识别不出来就返回 None，
    #   照常走下面的 D.agent / 关键词流程（不改变原有行为）。
    try:
        _cap = D.cap_router.route(user_input, state)
    except Exception:
        _cap = None
    if _cap:
        D.conv._append_conversation(state, "user", user_input)
        yield from D._run_capability(_cap, state)
        return

    # ── D.agent 主导（流式：边推理边显示，首字不再干等）──
    if D.agent_enabled():
        from .pure import ring_html
        inference_started = time.time()
        def inference_ring():
            return ring_html("对话推理", started_at=inference_started)
        # 预热的是 D.agent **实际要用**的模型：provider=tuned 时是微调服务，
        # 不能去预热 Ollama —— 那会白占 12.9GB 把微调模型挤出显存（踩过）
        if not D.agent.is_ready():
            yield "", state, *D._update_ui_with_note(state, "⏳ 正在加载对话模型，首次启动可能需要几分钟…", pending_input=user_input, ring=inference_ring())
            try:
                D.agent.warm_up()
            except Exception as exc:
                outcome['error'] = f'对话模型加载失败: {exc}'
                yield user_input, state, *D._update_ui_with_note(state, "对话模型加载失败，请检查服务后重试：" + str(exc)[:160])
                return
        yield "", state, *D._update_ui_with_note(state, "🤔 正在分析你的意图…", pending_input=user_input, ring=inference_ring())
        res, last_emit = None, 0.0
        try:
            for ev in D.conv.handle_agent_turn_stream(user_input):
                if "result" in ev:
                    res = ev["result"]
                    break
                partial, tchars = (ev.get("reply") or "").strip(), ev.get("thinking_chars") or 0
                now = time.time()
                if now - last_emit < 0.25:          # 限流：别把前端刷爆
                    continue
                last_emit = now
                if partial:
                    # 正文边生成边显示（尾部 700 字，够看清在写什么）
                    yield "", state, *D._update_ui_with_note(state, "✍️ " + partial[-700:], pending_input=user_input, ring=inference_ring())
                elif tchars:
                    yield "", state, *D._update_ui_with_note(state, f"🧠 正在推理…（{tchars} 字）", pending_input=user_input, ring=inference_ring())
        except Exception as e:
            outcome['error'] = f'对话流失败: {e}'
            # The D.agent may already have started an action. Do not replay the
            # same request through a second execution path after an exception.
            print(f"[DSH] ⚠️ D.agent 流式异常，停止本轮：{e!r}")
            current = D.conv.current_project or state
            entries = current.get("conversation") or []
            already_saved = bool(entries and entries[-1].get("role") == "user" and entries[-1].get("content") == user_input)
            yield "", current, *D._update_ui_with_note(
                current, "本轮处理遇到问题，请检查项目状态和已有产物：" + str(e)[:160],
                pending_input=None if already_saved else user_input)
            return
        if res:
            # 把决策过程摊开给用户看：先亮模型的真实推理结论，再亮它判断出的意图与动作
            gist = (res.get("thinking") or "").strip()
            if gist:
                yield "", res["project"], *D._update_ui_with_note(
                    res["project"], f"🧠 思考：{gist[:220]}{'…' if len(gist) > 220 else ''}")
            for s in (res.get("understanding") or [])[:3]:
                yield "", res["project"], *D._update_ui_with_note(res["project"], f"🎯 判断：{s}")
                time.sleep(0.2)
            act_names = [a["name"] for a in (res.get("actions") or [])]
            if act_names:
                yield "", res["project"], *D._update_ui_with_note(
                    res["project"], "⚙️ 执行：" + " → ".join(act_names))
            # 把这一轮真做出来的模型交给查看器（modeling 刚完成时 res 里带 glb）
            yield "", res["project"], *D._update_ui(res["project"], res.get("glb"),
                                                        ring=ring_html("对话推理", time.time() - inference_started, done=True))
            return

    phase = (state or {}).get("phase", "empty")
    intent, _ = D.ic.classify(user_input, phase)

    # ── 需求聊天：流式 LLM 总结（empty/confirm/refining 都可以一直聊，累积上下文）──
    if phase in ("empty", "confirm", "refining") and \
            intent in (D.ic.Intent.DESCRIBE_OBJECT, D.ic.Intent.REFINE):
        st, resolved, params = D.conv.prepare_describe(user_input)
        # 模型若不在内存里，先补预热（否则首字要等 10s 冷加载）
        if not D.describer.is_model_resident():
            yield "", st, *D._update_ui_with_note(st, "⏳ 首次加载对话模型，请稍候…", pending_input=user_input)
            D.describer.warm_up_ollama()

        # ── 理解过程：把 AI 怎么解析这条需求逐条摊开给用户看 ──
        notes = params.get("notes") or [resolved]
        p = params
        size = p.get("size_mm")
        size_txt = f"{size:g}mm" if isinstance(size, (int, float)) else "未指定"
        steps = [
            f"⏳ 正在理解你的需求…",
            (f"🔍 第 {len(notes)} 轮 · 解析到：{resolved[:46]}"
             if params.get("followup") else f"🔍 识别主体：{resolved[:46]}"),
            ("📐 本轮实际改动：" + "；".join(params.get("changes") or []))
            if params.get("changes") else "📐 本轮未改动颜色/尺寸/风格",
            (f"🧠 综合 {len(notes)} 轮上下文 → 风格 {p.get('style')} ｜ 尺寸 {size_txt}"
             f" ｜ 颜色 {p.get('color')} ｜ 模型 {p.get('model')}"),
        ]
        for s in steps:
            yield "", st, *D._update_ui_with_note(st, s, pending_input=user_input)
            time.sleep(0.35)          # 留出可读时间，否则几条会瞬间闪过

        yield "", st, *D._update_ui_with_note(st, "✍️ 正在组织总结…", pending_input=user_input)
        acc = ""
        for partial in D.describer.generate_confirm_response_stream(user_input, resolved, params):
            acc = partial
            yield "", st, *D._update_ui_with_note(st, acc, pending_input=user_input)
        if not acc:
            acc = D.describer._fallback_confirm_response(user_input, resolved, params)
            yield "", st, *D._update_ui_with_note(st, acc, pending_input=user_input)
        result = D.conv.finish_reply(st, user_input, acc)
        yield "", result["project"], *D._update_ui(result["project"])
        return

    # ── 其它阶段：普通流程（细化/生图/选图等本身秒回）──
    yield "", state, *D._update_ui_with_note(state, "⏳ 正在处理…", pending_input=user_input)
    result = D.conv.handle_user_input(user_input)
    # 若这轮触发了 3D，result 带 glb（交给查看器；模型留在本组，轮转推迟到下一条消息）
    yield "", result["project"], *D._update_ui(result["project"], result.get("glb"))

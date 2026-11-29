"""铸想 ForgeForm v3 — 对话式 AI 工作流
对话确认需求 → 生图 → 对话确认/修改 → 建模（自动新建对话组）
"""
import sys, json, time, re
import json
import os
from pathlib import Path
import threading
import atexit

import gradio as gr

sys.path.insert(0, str(Path(__file__).parent))
from backend.env import ROOT, COMFYUI_DIR, ensure_dirs, ensure_config

# 首次运行：config.json 不存在就从 config.example.json 复制一份，并建好输出目录。
# 必须在 import 其它 backend 模块之前 —— describer / conversation 在模块级就会读 config.json。
ensure_config()
ensure_dirs()

from backend.conversation import ConversationManager, agent_enabled  # noqa: E402
from backend import agent  # noqa: E402
from backend import bambu_print  # noqa: E402
from backend import monitor  # noqa: E402
from backend.startup import StartupChecker  # noqa: E402
from backend import describer  # noqa: E402
from backend import ui_contract as _uic
from backend import project_manager as pm  # noqa: E402  # 参考图上传要用（save_selected_image / save_project）
from backend import intent_classifier as ic  # noqa: E402
from backend import asset_ui  # 产物库（左列）
from backend import capability_router as cap_router  # noqa: E402  # 能力路由（绑骨骼/上色/精修/动画）
from backend import assets as asset_store  # noqa: E402  # 资产库（统一登记产物）

conv = ConversationManager()


# ─── 启动时后台拉起 ComfyUI/Ollama（独立线程，不阻塞 app）───
def _gpu_busy_lock() -> str:
    """有训练在跑就别抢显存（20GB 卡装不下 14B 训练 + 12GB 常驻对话模型）。

    train_v8.py 起训时写 finetune/TRAINING.lock，结束时删。存在就跳过预热 ——
    否则任何脚本 import app.py 都会把对话模型拉回显存，把训练拖慢 3 倍以上（实测）。
    """
    lock = Path(__file__).parent / "finetune" / "TRAINING.lock"
    return str(lock) if lock.exists() else ""


def _background_bootstrap():
    """后台自检（不再预热对话/生图模型）。

    2026-10-22 宇凯要求：铸想界面**常驻在线**，但**不加载模型**；
    有人提交问题 / 点生成时才加载所需模型。
    所以这里只探活/拉起服务进程，绝不 warm_up 模型；
    首次对话的 warm_up 仍由 on_submit 里的 agent.is_ready() 分支完成。
    """
    from backend import agent as _agent
    lock = _gpu_busy_lock()
    checker = StartupChecker()

    # 只拉起微调对话服务进程（不加载权重）；模型在首条消息时懒加载。
    if not lock and _agent._provider() == "tuned":
        try:
            checker.ensure_tuned_service()
            print("[bootstrap] 微调对话服务已就绪（模型未加载，等首条消息）")
        except Exception as e:
            print(f"[bootstrap] 微调对话服务探活异常: {e!r}")

    # ── 再做重量级自检（ComfyUI/Ollama 拉起可能要 60s+）──
    try:
        checker.check_all()  # 会检测 ComfyUI 离线→自动启动，Ollama 离线→自动启动
        # 把非 ok 的结果打出来：自动拉起失败时用户/我都能在日志里看到原因，
        # 而不是只感觉到"agent 变笨了"（其实是服务没起来、静默回退了关键词路径）
        checker.log_summary()
        print("[bootstrap] 后台自检完成（模型均未预热）")

    except Exception as e:
        print(f"[bootstrap] 自检异常: {e}")

    # ── 显存看门狗：闲置 N 分钟后把 ComfyUI 占的显存还回去 ──
    #
    # 刻意放在上面那个 try **外面**：自检失败是它自己的事，
    # 不该连带把看门狗一起关掉 —— 否则"ComfyUI 起不来"这种
    # 恰恰需要看门狗兜底的场景，反而没有看门狗。
    # daemon 线程，随主进程退出，不需要显式关闭。
    try:
        from backend import idle_watchdog
        _cfg = json.loads(
            (Path(__file__).parent / "config.json").read_text(encoding="utf-8-sig")
        )
        idle_watchdog.start(_cfg)
    except Exception as e:
        print(f"[bootstrap] 显存看门狗启动失败（不影响使用）: {e!r}")

    if lock:
        print(f"[bootstrap] 检测到训练进行中（{lock}），跳过预热，把显存留给训练")
    print("[bootstrap] 模型按需加载：首条消息 / 首次生成时再 warm_up")


_bootstrap_thread = threading.Thread(target=_background_bootstrap, daemon=True)
if __name__ == "__main__" and os.environ.get("FORGEFORM_SKIP_BOOTSTRAP") != "1":
    _bootstrap_thread.start()


# ─── 关铸梦时自动卸载对话大模型（释放内存/显存）───
def _shutdown_cleanup():
    """进程退出时卸载 Ollama 对话模型，释放内存"""
    try:
        describer.unload_ollama()
        print("[shutdown] 已卸载对话大模型，释放内存")
    except Exception:
        pass


# 只在真正启动本应用时注册：避免其它进程 import app 后退出就误卸载共享的 Ollama 模型
if __name__ == "__main__":
    atexit.register(_shutdown_cleanup)


# ══════════════════════════════════════════════════════════════════
# 硬件监控
# ══════════════════════════════════════════════════════════════════
def svg_ring(pct, label, sub, color, size=80):
    r = 40
    c = 2 * 3.14159 * r
    off = c * (1 - min(pct, 100) / 100)
    return (
        f'<div class="ring-card">'
        f'<svg viewBox="0 0 120 120" width="{size}" height="{size}">'
        f'<circle cx="60" cy="60" r="{r}" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="7"/>'
        f'<circle cx="60" cy="60" r="{r}" fill="none" stroke="{color}" stroke-width="7"'
        f' stroke-dasharray="{c:.1f}" stroke-dashoffset="{off:.1f}" stroke-linecap="round"'
        f' transform="rotate(-90 60 60)"/>'
        f'<text x="60" y="55" text-anchor="middle" fill="#e2e2e8" font-size="20" font-weight="700"'
        f' font-family="system-ui,sans-serif">{pct}%</text>'
        f'<text x="60" y="72" text-anchor="middle" fill="#888" font-size="9"'
        f' font-family="system-ui,sans-serif">{sub}</text>'
        f'</svg>'
        f'<div style="margin-top:4px;color:{color};font-weight:600;font-size:12px">{label}</div>'
        f'</div>'
    )


def monitor_html() -> str:
    try:
        devs = monitor.get_gpu_devices()
        gpu = devs[0] if devs else {}
        vram_pct = int(100 * gpu.get("vram_used", 0) / max(gpu.get("vram_total", 1), 1))
        vram_str = f'{gpu.get("vram_used",0)//1024}G / {gpu.get("vram_total",0)//1024}G'
    except Exception:
        vram_pct = 0
        vram_str = "N/A"
    return svg_ring(vram_pct, "VRAM", vram_str, "#a78bfa")


# ══════════════════════════════════════════════════════════════════
# 侧边栏
# ══════════════════════════════════════════════════════════════════
def build_sidebar(state: dict) -> str:
    phase = state.get("phase", "empty")
    folder = state.get("folder", "")
    folder_short = folder[:18] + "…" if len(folder) > 18 else folder

    PHASE_CN = {
        "empty": "待描述", "confirm": "需求确认", "refining": "细化要求",
        "generating": "生成图片中", "selecting": "已出图", "editing": "修改图片",
        "3d": "3D 建模中", "stl": "已导出", "done": "已完成", "thinking": "思考中",
    }
    phase_txt = PHASE_CN.get(phase, phase)
    phase_done = phase in ("stl", "done")

    steps = [("confirm", "◐", "图片"), ("selecting", "◈", "选图"),
             ("3d", "◇", "3D"), ("stl", "▤", "STL")]
    order = ["empty", "confirm", "generating", "selecting", "editing", "3d", "stl", "done"]
    cur = order.index(phase) if phase in order else 0

    pipe_html = '<div class="pipe-row">'
    step_phases = ["confirm", "selecting", "3d", "stl"]
    for key, icon, name in steps:
        idx = step_phases.index(key)
        active = key == phase or (phase == "generating" and key == "confirm") \
                 or (phase == "editing" and key == "selecting") or (phase == "refining" and key == "confirm")
        cls = "pipe-step done" if (idx < cur - 1 and cur > 1) else ("pipe-step active" if active else "pipe-step")
        pipe_html += f'<div class="{cls}">{icon}<br><small>{name}</small></div>'
        if idx < 3:
            pipe_html += '<div class="pipe-arrow">→</div>'
    pipe_html += '</div>'

    params = state.get("auto_params", {}) or {}
    params_html = ""
    if params:
        size = params.get("size_mm")
        size_txt = f"{size:g}mm" if isinstance(size, (int, float)) else "—"
        params_html = (
            '<div class="sb-sec"><div class="sb-label">当前参数</div>'
            f'<div class="kv"><span class="k">风格</span><span class="v">{params.get("style", "—")}</span></div>'
            f'<div class="kv"><span class="k">尺寸</span><span class="v">{size_txt}</span></div>'
            f'<div class="kv"><span class="k">颜色</span><span class="v">{params.get("color", "—")}</span></div>'
            f'<div class="kv"><span class="k">生图模型</span><span class="v">{params.get("model", "—")}</span></div>'
            '</div>'
        )

    # ★ 2026-11-15：产物清单。之前这里只有「✓ 已就绪 / ✓ 已导出」两行字，
    #   用户拿不到文件 —— 模型和 STL 明明已经生成了，却只能自己去 outputs/ 里翻。
    #   现在每个产物一行：名字 + 大小 + 下载。
    #   Gradio 5.x 的可访问路径是 /gradio_api/file=<绝对路径>。
    def _furl(path_str: str) -> str:
        if not path_str:
            return ""
        pth = Path(path_str)
        if not pth.is_file() or pth.stat().st_size <= 0:
            return ""
        return "/gradio_api/file=" + pth.as_posix()

    def _fsize(path_str: str) -> str:
        try:
            n = Path(path_str).stat().st_size
            return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"
        except Exception:
            return ""

    rows = []
    sel = state.get("selected") or ""
    if not sel:
        cands = state.get("candidates") or []
        sel = cands[0] if cands else ""
    u = _furl(sel)
    if u:
        rows.append(("◈", "选中图", _fsize(sel), u))

    glb = state.get("glb_path", "")
    u = _furl(glb)
    if u:
        rows.append(("◇", "3D 模型 .glb", _fsize(glb), u))

    stl = state.get("stl_path", "")
    u = _furl(stl)
    if u:
        rows.append(("▤", "打印模型 .stl", _fsize(stl), u))

    # ★ 2026-11-15：模型详情（厂商/量化/框架/本机实测耗时）。
    #   之前只显示名字，用户不知道 Q5_K_M 是几 bit、哪个公司的、跑一张要多久。
    detail_html = ""
    try:
        _cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        from backend.model_info import describe as _describe
        _pk = ((_cfg.get("stages") or {}).get("image") or {}).get("default_model", "")
        _mk = ((_cfg.get("stages") or {}).get("3d") or {}).get("default_model", "")
        _pi = _describe(_pk, (((_cfg.get("models") or {}).get("image") or {}).get(_pk) or {}))
        _mi = _describe(_mk, (((_cfg.get("models") or {}).get("3d") or {}).get(_mk) or {}))
        from backend.model_info import describe_llm as _describe_llm
        _cl = _describe_llm()

        def _row(label, val):
            if not val:
                return ""
            return (f'<div class="kv"><span class="k">{label}</span>'
                    f'<span class="v">{val}</span></div>')

        detail_html = (
            '<details class="sb-details"><summary>模型详情</summary>'
            '<div class="sb-sec">'
            '<div class="mi-head">出图 · ' + str(_pi.get("family") or _pi.get("name") or "—") + '</div>'
            + _row("厂商", _pi.get("vendor", ""))
            + _row("参数", _pi.get("params", ""))
            + _row("量化", _pi.get("quant", ""))
            + _row("框架", _pi.get("backend", ""))
            + _row("耗时", _pi.get("timing", ""))
            + _row("许可", _pi.get("license", ""))
            + '<div class="mi-head" style="margin-top:10px">建模 · '
            + str(_mi.get("family") or _mi.get("name") or "—") + '</div>'
            + _row("厂商", _mi.get("vendor", ""))
            + _row("参数量", _mi.get("params", ""))
            + _row("量化", _mi.get("quant", ""))
            + _row("框架", _mi.get("backend", ""))
            + _row("耗时", _mi.get("timing", ""))
            + _row("许可", _mi.get("license", ""))
            + '<div class="mi-head" style="margin-top:10px">对话 · LLM</div>'
            + _row("厂商", _cl.get("vendor", ""))
            + _row("模型", _cl.get("family", "") or _cl.get("name", ""))
            + _row("架构", _cl.get("arch", ""))
            + _row("量化", _cl.get("quant", ""))
            + _row("框架", _cl.get("backend", ""))
            + _row("吞吐", _cl.get("timing", ""))
            + '</div>'
            + '</details>'
        )

    except Exception as _e:
        detail_html = ""

    # ★ 2026-11-15：当前模型 + 质量档。用户看不到"现在到底用哪个模型、
    #   什么精度档"，只能靠猜。这里从 config 里读真实值显示出来。
    model_html = ""
    try:
        _cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        _img_key = ((_cfg.get("stages") or {}).get("image") or {}).get("default_model", "")
        _3d_key = ((_cfg.get("stages") or {}).get("3d") or {}).get("default_model", "")
        _img_m = ((_cfg.get("models") or {}).get("image") or {}).get(_img_key) or {}
        _3d_m = ((_cfg.get("models") or {}).get("3d") or {}).get(_3d_key) or {}
        _img_name = _img_m.get("name") or _img_key or "—"
        _3d_name = _3d_m.get("name") or _3d_key or "—"
        _oct = _3d_m.get("octree_resolution") or _3d_m.get("octree") or "—"
        _guid = _3d_m.get("guidance_scale") or "—"
        _stp = _3d_m.get("steps") or "—"
        model_html = (
            '<div class="sb-sec"><div class="sb-label">当前模型</div>'
            f'<div class="kv"><span class="k">出图</span><span class="v">{_img_name}</span></div>'
            f'<div class="kv"><span class="k">建模</span><span class="v">{_3d_name}</span></div>'
            f'<div class="kv"><span class="k">精度</span><span class="v">octree {_oct} · {_stp} 步 · gs {_guid}</span></div>'
            '</div>'
        )
    except Exception:
        model_html = ""

    art_html = ""
    if rows:
        body = "".join(
            f'<a class="art-row" href="{u}" target="_blank" rel="noopener" download>'
            f'<span class="art-ico">{ico}</span>'
            f'<span class="art-name">{name}</span>'
            f'<span class="art-size">{size}</span>'
            f'<span class="art-dl">下载</span></a>'
            for ico, name, size, u in rows
        )
        art_html = ('<div class="sb-sec"><div class="sb-label">产物（点击下载）</div>'
                    f'{body}</div>')
    else:
        art_html = ('<div class="sb-sec"><div class="sb-label">产物</div>'
                    '<div class="art-empty">还没有产物 —— 先描述需求，再点「生成图片」</div></div>')

    glb_html = ""
    stl_html = ""

    folder_html = (f'<div class="sb-sec"><div class="sb-label">项目文件夹</div>'
                   f'<div class="folder-name">{folder_short}</div></div>')

    badge_cls = "phase-badge done" if phase_done else "phase-badge"
    return f"""
<div class="sidebar">
    <div class="sb-head">
        <div class="sb-title">当前项目</div>
        <div class="{badge_cls}">{phase_txt}</div>
    </div>
    <div class="sb-body">
        {params_html}
        {model_html}
        {detail_html}
        {art_html}
        {glb_html}
        {stl_html}
        <div class="sb-sec">
            <div class="sb-label">链路进度</div>
            {pipe_html}
        </div>
        {folder_html}
    </div>
</div>
"""


# ══════════════════════════════════════════════════════════════════
# CSS
# ══════════════════════════════════════════════════════════════════
# 视觉系统 v2（2026-11-27）：creative.css 保留结构基础，forgeform.css 接管全部视觉
CSS = (ROOT / "ui" / "creative.css").read_text(encoding="utf-8")
# 2026-11-29：打磨样式单独一个文件，便于回滚
_polish = ROOT / "ui" / "polish-2026-11-29.css"
if _polish.is_file():
    CSS += "\n" + _polish.read_text(encoding="utf-8")
CSS += "\n\n/* ── forgeform.css (v2 design system) ── */\n"
CSS += (ROOT / "ui" / "forgeform.css").read_text(encoding="utf-8")


THEME_JS = r"""() => {
  const setTheme = value => { document.body.dataset.ffTheme = value === 'light' ? 'light' : 'dark'; };
  setTheme(new URLSearchParams(location.search).get('__theme'));
  if (!window.__forgeThemeBound) {
    window.__forgeThemeBound = true;
    window.addEventListener('message', event => {
      if (event.source === window.parent && event.data && event.data.type === 'forgeform-theme') setTheme(event.data.theme);
    });
  }
}"""


# Gradio 主题（字体/圆角/品牌色统一交给主题，CSS 只做细调）
THEME = None
try:
    THEME = gr.themes.Soft(
        primary_hue=gr.themes.colors.violet,
        neutral_hue=gr.themes.colors.slate,
        spacing_size=gr.themes.sizes.spacing_md,
        radius_size=gr.themes.sizes.radius_md,
        font=["Inter", "-apple-system", "BlinkMacSystemFont", "Segoe UI",
              "Noto Sans SC", "Microsoft YaHei", "system-ui", "sans-serif"],
        font_mono=["ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
    ).set(
        body_background_fill="#0e1116",
        body_text_color="#e7eaf0",
        block_background_fill="#171b24",
        block_border_color="rgba(255,255,255,0.07)",
        block_label_text_color="#98a1b0",
        input_background_fill="#171b24",
        input_border_color="rgba(255,255,255,0.13)",
        button_primary_background_fill="#7c5cff",
        button_primary_background_fill_hover="#9179ff",
        button_primary_text_color="#ffffff",
        button_secondary_background_fill="#171b24",
        button_secondary_text_color="#e7eaf0",
        border_color_primary="rgba(255,255,255,0.07)",
    )
except Exception as _e:  # 主题 API 变动时不影响启动
    print(f"[DSH] 主题构建跳过: {_e}")


# ══════════════════════════════════════════════════════════════════
# UI 事件
# ══════════════════════════════════════════════════════════════════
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


def on_calibrate(state: dict):
    """跑一次本机实测（对话吞吐），刷新侧栏。

    出图/建模不在这里测 —— 那要占着显存跑几分钟，而用户点这个按钮通常
    只是想知道"我这台机器大概多快"。它们的样本在第一次真实生成时自动累积。
    """
    msg = ""
    try:
        import subprocess
        import sys as _sys
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        proc = subprocess.run(
            [_sys.executable, "-u", str(ROOT / "tools" / "calibrate.py"), "--quick"],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if "tok/s" in ln]
        msg = lines[-1] if lines else "校准完成（没拿到吞吐数字）"
    except Exception as exc:
        msg = f"校准失败：{type(exc).__name__}: {exc}"
    return build_sidebar(state or {}), msg


def on_model_change(img_key: str, key_3d: str, state: dict):
    """切换出图/建模模型：写进 state，刷新侧栏，顺便落盘。"""
    state = dict(state or {})
    if img_key:
        state["image_model"] = img_key
    if key_3d:
        state["model_3d"] = key_3d
    try:
        pm.save_project(state)
    except Exception:
        pass
    return state, build_sidebar(state)


def on_quality_change(q: str, state: dict):
    """精度档切换：写进 state 的两处，刷新侧栏显示。"""
    state = dict(state or {})
    q = q or "高质量"
    state["quality"] = q
    ap = dict(state.get("auto_params") or {})
    ap["quality_3d"] = q
    state["auto_params"] = ap
    try:
        pm.save_project(state)
    except Exception:
        pass
    return state, build_sidebar(state)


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


def _update_ui_with_note(state: dict, note: str, glb_override: str = None, ring: str = None,
                         pending_input: str = None):
    """Show transient progress and the pending user turn without persisting it twice."""
    vals = list(_update_ui(state, glb_override, ring))
    vals[0] = list(vals[0]) + [[pending_input if pending_input else None, note]]
    if pending_input:
        vals[1] = gr.update(visible=False)
    return tuple(vals)


def on_submit(user_input: str, state: dict):
    """提交输入（generator）。

    2026-09-22：**agent 优先** —— 让 LLM 读对话决定这一轮要做什么动作
    （改参数/出图/改图/建模/导 STL/打印/新建组/纯问答），后端校验并执行。
    agent 不可用/解析失败时才回退下面的关键词+流式路径。
    """
    if not user_input or not user_input.strip():
        # ★ 2026-11-18 实测：空输入原来直接 `return`，聊天框看起来"点了发送没反应"，
        #   用户会以为卡了（实测还出现过把上一轮的回复原样留着）。
        #   现在明确回一句提示，并把输入框清掉。
        _hint = ("想做一个什么？一句话就行 —— 比如「一个直径 90mm 的六边形笔筒，"
                 "壁厚 3mm」。也可以先上传一张图片，我按图改。")
        try:
            st = state or {}
            # 聊天记录读的是 state["conversation"]（不是 messages）
            # _chat_value 只认 ai_reply 字段（content 是用户侧）
            st.setdefault("conversation", []).append({"role": "assistant",
                                                      "ai_reply": _hint})
        except Exception:
            st = state
        yield "", st, *_update_ui(st)
        return

    # Render the user's message before model warm-up or any other slow work.
    yield "", state, *_update_ui_with_note(state, "正在处理…", pending_input=user_input)

    # ★ 2026-11-27：能力路由 —— 「给它绑骨骼 / 上个色 / 精修一下 / 做个走路动画」
    #   这类指令不需要 LLM 理解，直接调产品入口干活。识别不出来就返回 None，
    #   照常走下面的 agent / 关键词流程（不改变原有行为）。
    try:
        _cap = cap_router.route(user_input, state)
    except Exception:
        _cap = None
    if _cap:
        conv._append_conversation(state, "user", user_input)
        yield from _run_capability(_cap, state)
        return

    # ── agent 主导（流式：边推理边显示，首字不再干等）──
    if agent_enabled():
        # 预热的是 agent **实际要用**的模型：provider=tuned 时是微调服务，
        # 不能去预热 Ollama —— 那会白占 12.9GB 把微调模型挤出显存（踩过）
        if not agent.is_ready():
            yield "", state, *_update_ui_with_note(state, "⏳ 正在加载对话模型，首次启动可能需要几分钟…", pending_input=user_input)
            try:
                agent.warm_up()
            except Exception as exc:
                yield user_input, state, *_update_ui_with_note(state, "对话模型加载失败，请检查服务后重试：" + str(exc)[:160])
                return
        yield "", state, *_update_ui_with_note(state, "🤔 正在分析你的意图…", pending_input=user_input)
        res, last_emit = None, 0.0
        try:
            for ev in conv.handle_agent_turn_stream(user_input):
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
                    yield "", state, *_update_ui_with_note(state, "✍️ " + partial[-700:], pending_input=user_input)
                elif tchars:
                    yield "", state, *_update_ui_with_note(state, f"🧠 正在推理…（{tchars} 字）", pending_input=user_input)
        except Exception as e:
            # The agent may already have started an action. Do not replay the
            # same request through a second execution path after an exception.
            print(f"[DSH] ⚠️ agent 流式异常，停止本轮：{e!r}")
            current = conv.current_project or state
            entries = current.get("conversation") or []
            already_saved = bool(entries and entries[-1].get("role") == "user" and entries[-1].get("content") == user_input)
            yield "", current, *_update_ui_with_note(
                current, "本轮处理遇到问题，请检查项目状态和已有产物：" + str(e)[:160],
                pending_input=None if already_saved else user_input)
            return
        if res:
            # 把决策过程摊开给用户看：先亮模型的真实推理结论，再亮它判断出的意图与动作
            gist = (res.get("thinking") or "").strip()
            if gist:
                yield "", res["project"], *_update_ui_with_note(
                    res["project"], f"🧠 思考：{gist[:220]}{'…' if len(gist) > 220 else ''}")
            for s in (res.get("understanding") or [])[:3]:
                yield "", res["project"], *_update_ui_with_note(res["project"], f"🎯 判断：{s}")
                time.sleep(0.2)
            act_names = [a["name"] for a in (res.get("actions") or [])]
            if act_names:
                yield "", res["project"], *_update_ui_with_note(
                    res["project"], "⚙️ 执行：" + " → ".join(act_names))
            # 把这一轮真做出来的模型交给查看器（modeling 刚完成时 res 里带 glb）
            yield "", res["project"], *_update_ui(res["project"], res.get("glb"))
            return

    phase = (state or {}).get("phase", "empty")
    intent, _ = ic.classify(user_input, phase)

    # ── 需求聊天：流式 LLM 总结（empty/confirm/refining 都可以一直聊，累积上下文）──
    if phase in ("empty", "confirm", "refining") and \
            intent in (ic.Intent.DESCRIBE_OBJECT, ic.Intent.REFINE):
        st, resolved, params = conv.prepare_describe(user_input)
        # 模型若不在内存里，先补预热（否则首字要等 10s 冷加载）
        if not describer.is_model_resident():
            yield "", st, *_update_ui_with_note(st, "⏳ 首次加载对话模型，请稍候…", pending_input=user_input)
            describer.warm_up_ollama()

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
            yield "", st, *_update_ui_with_note(st, s, pending_input=user_input)
            time.sleep(0.35)          # 留出可读时间，否则几条会瞬间闪过

        yield "", st, *_update_ui_with_note(st, "✍️ 正在组织总结…", pending_input=user_input)
        acc = ""
        for partial in describer.generate_confirm_response_stream(user_input, resolved, params):
            acc = partial
            yield "", st, *_update_ui_with_note(st, acc, pending_input=user_input)
        if not acc:
            acc = describer._fallback_confirm_response(user_input, resolved, params)
            yield "", st, *_update_ui_with_note(st, acc, pending_input=user_input)
        result = conv.finish_reply(st, user_input, acc)
        yield "", result["project"], *_update_ui(result["project"])
        return

    # ── 其它阶段：普通流程（细化/生图/选图等本身秒回）──
    yield "", state, *_update_ui_with_note(state, "⏳ 正在处理…", pending_input=user_input)
    result = conv.handle_user_input(user_input)
    # 若这轮触发了 3D，result 带 glb（交给查看器；模型留在本组，轮转推迟到下一条消息）
    yield "", result["project"], *_update_ui(result["project"], result.get("glb"))


def on_btn_refine(state: dict):
    """继续细化要求（2026-09-25 修：同步函数 → generator，否则 Gradio 不响应）"""
    if state is None:
        state = {}
    result = conv.handle_user_input("继续细化要求")
    state = result.get("project", state)
    yield state, *_update_ui(state)


def _default_3d_model() -> str:
    """config.json 里的默认 3D 模型（别用 conv.config —— ConversationManager 没有 self.config，
    照 backend/conversation.agent_enabled() 的读法直接读文件）。"""
    try:
        cfg = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8-sig"))
        wanted = (cfg.get("stages", {}).get("3d", {}).get("default_model")
                  or ((cfg.get("models") or {}).get("active") or {}).get("3d")
                  or "hunyuan21")
        # 2026-11-29：默认模型权重不可用时换成能用的（否则点建模只会弹失败）
        try:
            from backend import model_manager as _mm
            rows = {r["key"]: r for r in _mm.list_models() if r["kind"] == "3d"}
            if rows.get(wanted, {}).get("installed"):
                return wanted
            alt = _mm.usable("3d")
            return alt or wanted
        except Exception:
            return wanted
    except Exception:
        return "hunyuan21"


def _select_prepared_reference(state: dict, source: str) -> str:
    from uuid import uuid4
    from PIL import Image
    from backend.preprocess import prepare

    project = Path(state["path"])
    candidates = project / "candidates"
    candidates.mkdir(parents=True, exist_ok=True)
    stem = f"ref_{uuid4().hex}"
    prepared = candidates / f"{stem}_prep.png"
    result = prepare(source, out_path=str(prepared), clean_fragments=True, require_foreground=True)
    if not result["ok"]:
        raise ValueError(result["error"])

    preview_dir = project / "reference_previews"
    preview_dir.mkdir(exist_ok=True)
    preview = preview_dir / f"{stem}.png"
    with Image.open(prepared) as subject:
        white = Image.new("RGB", subject.size, "white")
        white.paste(subject, mask=subject.getchannel("A"))
        white.save(preview)

    paths = list(state.get("candidates") or [])
    paths.append(str(prepared))
    pm.save_selected_image(project, prepared.read_bytes())
    conv.cancel_autopilot(state, "已选择参考图")
    state.update(candidates=paths, selected_idx=len(paths) - 1, selected=str(prepared),
                 ref_upload=str(preview), phase="selecting", img_stage="hd")
    return str(preview)


def on_reference_uploaded(file_obj, state: dict):
    """用户上传一张参考图 → 直接作为本组的"已选图"，点「生成建模」就按它建模。

    为什么需要这一步（宇凯 2026-09-23："我要熊大，但图像只是给了一个卡通小熊"）：
    熊大是 IP 角色，**任何纯文字生图模型都只能猜** ✗ —— 换多大的模型都一样。
    可靠路线是"照这张图画"：让用户把参考图丢进来，直接拿它建模（或喂给图生图/编辑模型）。
    以前界面**完全没有上传入口** ✗，参考图只能靠联网搜（相关性还不稳）。
    """
    src = getattr(file_obj, "name", None) or (file_obj if isinstance(file_obj, str) else None)
    if not src or not Path(src).exists():
        src = getattr(file_obj, "path", None)          # gr.File 新版把路径放 .path
    if not src or not Path(src).exists():
        yield state, *_update_ui_with_note(state, "没读到图片文件，换一张再试（png/jpg/webp）。")
        return
    try:
        if not state or not state.get("path"):
            state = pm.create_project()
        preview = _select_prepared_reference(state, src)
        conv._append_conversation(state, "user", "（上传了一张参考图）", "", images=[preview])
        conv._append_conversation(state, "assistant", "",
            "已清理参考图。可直接点 **生成 3D**，也可以在下方输入修改要求。", images=[preview])
        pm.save_project(state)
        yield state, *_update_ui_with_note(state, "参考图已就位，可以生成 3D")
    except Exception as e:
        yield state, *_update_ui_with_note(state, f"参考图处理失败：{e!r}")


def on_reference_search(query: str, state: dict):
    """agent 联网找参考图（2026-09-24 新增）。

    输入中文/英文角色名 → 多语查询扩写 → web_ref.find_character_image 搜图 + 抠白底
    → 落进本组 candidates/ → 用户在对话框气泡里**看到图**后**自己点 🎯 采用为参考图**。

    关键改动（2026-09-24 端到端发现）：之前这里自动写 state["ref_upload"] = dst，
    Bing 拿的图跟用户描述无关时**整条链路跑偏** ✗。现在必须用户确认（点 🎯 按钮）才标记为参考图。
    经验：Bing 对中文 IP 名（如"熊大"）会返回动物；先查英文别名（Briar Bear）才命中 IP。
    """
    from backend import web_ref as _web_ref
    if not state or not state.get("path"):
        yield state, *_update_ui_with_note(state, "还没建对话组，先发一句话再找参考图。")
        return
    q = (query or "").strip()
    if not q:
        yield state, *_update_ui_with_note(state, "输入角色名（中/英都行，英文优先）。")
        return
    try:
        yield state, *_update_ui_with_note(state, f"🔍 正在网上找「{q}」的参考图…")
        ref = _web_ref.find_character_image(q, limit=8, timeout=25)
        if not ref or not ref.get("image"):
            yield state, *_update_ui_with_note(
                state, f"未找到「{q}」的可用参考图。试试英文名（如 Briar Bear），或直接用 🖼 上传。")
            return
        proj = Path(state["path"]); cdir = proj / "candidates"; cdir.mkdir(parents=True, exist_ok=True)
        img = ref["image"]
        if img.mode != "RGB": img = img.convert("RGB")
        dst = cdir / f"ref_search_{int(time.time())}.png"
        img.save(dst, "PNG")
        cands = list(state.get("candidates") or [])
        cands.append(str(dst))
        state["candidates"] = cands
        state["selected_idx"] = len(cands) - 1
        state["selected"] = str(dst)
        # ★ 不再自动 ref_upload —— 必须用户点「🎯 采用为参考图」才标（端到端 bug A 修）
        state["ref_upload_pending"] = True
        state["phase"] = "selecting"
        conv._append_conversation(
            state, "user", f"（联网找参考图：{q}）", "")
        # 把图嵌进对话气泡 → 用户一眼看到是不是想要的
        conv._append_conversation(
            state, "assistant", "", (
                f"🌐 联网找到了 1 张候选参考图（{dst.name}）。\n\n"
                "**先看一眼是不是你想要的** —— IP 角色 Bing 不一定能拿到对的；\n"
                "如果对，点 **🎯 采用为参考图**（点错就上传你自己的）；\n"
                "如果**不对**（如搜熊大却看到动物/无关图），点 **生成 3D** 改用纯文字生成。",
            ), images=[str(dst)])
        pm.save_project(state)
        yield state, *_update_ui_with_note(
            state, f"🌐 联网候选图已就位（{dst.name}）→ 看气泡里的图，点 🎯 采用为参考图 或 🧊 直接生成")
    except Exception as e:
        yield state, *_update_ui_with_note(state, f"联网找图失败：{e!r}")


def on_adopt_as_reference(state: dict):
    """把当前 selected 标为参考图（用户手动采纳 → state.ref_upload）。

    这是 on_reference_search 之后的"确认采用"步骤。没有这一步的话，Bing 拿的不相关图
    会直接进 2.1 参考图分支、整条链跑偏（端到端 bug A）。"""
    if not state or not state.get("selected"):
        yield state, *_update_ui_with_note(state, "还没图可选 — 上传或联网找一张先。")
        return
    sel = state["selected"]
    state["ref_upload"] = sel
    state.pop("ref_upload_pending", None)
    try:
        pm.save_selected_image(Path(state["path"]), Path(sel).read_bytes())
    except Exception:
        pass
    pm.save_project(state)
    conv._append_conversation(
        state, "assistant", "",
        "✅ 已采纳为参考图。下一步点 **生成 3D** 就按这张图做 3D 摆件。")
    yield state, *_update_ui_with_note(state, "✅ 已采纳为参考图 → 点「生成 3D」按它建模")


def on_btn_generate(state: dict):
    """生图（流式 generator：先显示进度，再显示结果）。

    文案与进度环的数字都来自 backend/timings 的**实测中位**（不再是拍脑袋的"20-40 秒"）。
    """
    import backend.timings as T
    state["phase"] = "generating"
    conv._append_conversation(state, "assistant", "",
                              f"🎨 正在生成图片（512 预览）…实测通常 {T.human(T.estimate('image_512')[0])}")
    t0 = time.time()
    yield state, *_update_ui(state, ring=ring_html("image_512"))

    # 真正生成（阻塞十几秒）
    result = conv._do_generate_images(state)
    el = time.time() - t0
    yield result["project"], *_update_ui(result["project"], ring=ring_html("image_512", el, done=True))


def on_btn_model(state: dict):
    """生成建模（流式 generator：先显示进度，再显示结果）"""
    # 用户自己按了建模 → 撤掉「自动继续」布防，否则心跳到点会再跑一次（双跑 = 白烧 GPU）
    conv.cancel_autopilot(state, "用户手动点了生成建模")
    import backend.timings as T
    state["phase"] = "3d"
    _td_key = state.get("model_3d") or _default_3d_model()
    _q = (state.get("auto_params") or {}).get("quality_3d") or "高质量"
    _stage = T.stage_for_3d(_td_key or "hunyuan21", _q)
    conv._append_conversation(state, "assistant", "",
                              f"🧊 正在 3D 建模（{_td_key}，{_q}）…历史实测通常 {T.human(T.estimate(_stage)[0])}")
    t0 = time.time()
    yield state, *_update_ui(state, ring=ring_html(_stage))

    result = conv._do_generate_3d(state)
    el = time.time() - t0
    # 建模后 state 仍留在**本组**（轮转推迟到下一条消息，见 rotate_if_finished），
    # 用 result["glb"] 把刚建好的模型交给查看器
    yield result["project"], *_update_ui(result["project"], result.get("glb"),
                                        ring=ring_html(_stage, el, done=True))


def on_btn_export_stl(state: dict):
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
        yield state, *_update_ui_with_note(state, "还没有 3D 模型，先生成建模再导 STL。")
        return
    t0 = time.time()
    med, hi = T.estimate("stl")
    yield (state, *_update_ui_with_note(
        state,
        f"📦 正在把 GLB 转成 STL（水密化 + 按尺寸缩放）…实测通常 {T.human(med)}，"
        f"超大件最长见过 {T.human(hi)}",
        ring=ring_html("stl")))
    result = conv._do_export_stl(state)
    prj = result["project"]
    el = time.time() - t0
    stl = result.get("stl_path") or prj.get("stl_path") or ""
    # 注意按钮类的 yield 形状是 (state, chat, hero, …) —— state **在最前**（接线是
    # outputs=[state] + ui_outputs）。on_submit 那种 ("", state, …) 的形状在这里会把 "" 写进 state。
    reply = (result.get("reply") or "").strip() or f"STL 已导出（{T.human(el)}）"
    # 文件卡片不用在这里单独返回：state["stl_path"] 已写好，_update_ui 会按它显示卡片
    yield (prj, *_update_ui_with_note(prj, reply, ring=ring_html("stl", el, done=True)))
    yield (prj, *_update_ui(prj, ring=ring_html("stl", el, done=True)))


def on_upload_and_edit(file_obj, prompt: str, state: dict):
    """一次事件完成「上传参考图 + 按提示词改图」。

    站内 React 端不像 Gradio 页面那样有持久 gr.State，
    upload 和 edit 分成两个事件会丢 ref_upload；合并成一个事件最稳。
    """
    if file_obj is not None and not (state or {}).get("ref_upload"):
        for out in on_reference_uploaded(file_obj, state):
            state = out[0]
            yield out
        if not (state or {}).get("ref_upload"):
            return
    yield from on_edit_with_prompt(prompt, state)


def on_edit_with_prompt(prompt: str, state: dict):
    """上传图片 + 提示词 → 按提示词改图；不自动建模，用户再点「生成建模」。"""
    if state is None:
        state = {}
    src = state.get("ref_upload") or state.get("selected")
    text = (prompt or "").strip()
    if not src or not Path(src).exists():
        yield state, *_update_ui_with_note(state, "先点「🖼 上传图片」选一张图，再写要改什么。")
        return
    if not text:
        yield state, *_update_ui_with_note(state, "请在图片旁边写一句要改什么，比如「改成蓝色」「加一对翅膀」。")
        return
    conv.cancel_autopilot(state, "用户按提示词改图")
    t0 = time.time()
    yield state, *_update_ui(state, ring=ring_html("image_512"))
    try:
        from backend.pipeline import Pipeline

        edit_prompt = (
            f"{text}\nUse the reference image and preserve unchanged features. "
            "Keep one complete subject on a pure white background with no shadows, platform or debris."
        )
        pipe = Pipeline()
        model = state.get("image_model") or pipe.config.get("stages", {}).get("image", {}).get("default_model")
        results = pipe.generate_images(edit_prompt, count=1, model_key=model,
                                      quality_name="快速", resolution="512×512 (快速)",
                                      reference_image=src, skip_cache=True)
        if not results or not results[0].success:
            raise RuntimeError(results[0].error if results else "未返回修改后的图片")
        preview = _select_prepared_reference(state, results[0].output_path)
        conv._append_conversation(state, "user", text, "")
        conv._append_conversation(state, "assistant", "",
            "已按提示修改并清理图片。确认预览后可生成 3D。", images=[preview])
        pm.save_project(state)
        yield state, *_update_ui(state, ring=ring_html("image_512", time.time() - t0, done=True))
    except Exception as e:
        yield state, *_update_ui_with_note(state, f"改图失败：{e}")


def on_btn_edit(state: dict):
    """修改图片（2026-09-25 修：同步函数 → generator，否则 Gradio 不响应）"""
    if state is None:
        state = {}
    result = conv.handle_user_input("修改图片")
    state = result.get("project", state)
    yield state, *_update_ui(state)


def on_btn_new(state: dict):
    """新建对话组（generator：必须 yield 才能让 Gradio 拿到 state + UI 元组）。

    2026-09-25 修：之前是同步函数 `return result["project"]`，Gradio 看签名发现
    无 *args **kwargs 且只 1 个 dict 参数 → 它把 inputs/outputs 都吞了 → 实际 API
    `parameters=[] returns=[]`，点按钮什么也没发生（用户报"卡住没新建"）。
    改成 generator yield (state, *14 UI) → outputs=[state] + ui_outputs 一次性接住。
    """
    if state is None:
        state = {}
    # 换组了 → 旧组的「自动继续」布防作废（否则心跳会在新组里替他建模）
    conv.cancel_autopilot(state, "用户新建了对话组")
    result = conv._do_new_project()
    state = result["project"]
    # 新组欢迎气泡
    if result.get("reply"):
        conv._append_conversation(state, "assistant", "", result["reply"])
        pm.save_project(state)
    yield state, *_update_ui_with_note(state, "🆕 新对话组已创建 → 输入想做什么")


def arm_heartbeat(state: dict):
    """布防后打开「自动继续」心跳；没布防就保持关闭。

    单独挂到 on_submit / on_btn_generate 之后的 .then(...) —— 这样不用去改它们
    内部那一堆流式 yield 的形状（每个 yield 都要多带一个 timer 值，很容易漏 ✗）。
    空闲时绝不能让心跳开着：Gradio 会为每个 tick 事件显示"处理中"，界面就像一直在弹。
    """
    return gr.Timer(active=bool((state or {}).get("auto_deadline")))


def on_typing(state: dict):
    """用户**开始打字**就取消「自动继续」（未提交也算提要求），并关掉心跳。

    这是宇凯那句"5 秒内没有输入修改需求"的直接翻译：他在敲字 → 让位。
    走 save=False：每个按键都落盘会把磁盘写爆，而且刷新后布防丢失只是边缘情况。
    """
    if state and state.get("auto_deadline"):
        conv.cancel_autopilot(state, "用户正在输入", save=False)
        print("[DSH] 自动继续已取消：用户正在输入")
    return state, gr.Timer(active=False)


def on_switch_project(folder_name: str):
    proj = conv.switch_project(folder_name)
    return proj


def refresh_history():
    projects = conv.list_projects()
    choices = [p["folder"] for p in projects]
    labels = [f'{p["folder"][:19]} — {p["user_prompt"][:24] if p["user_prompt"] else "新对话"} [{p["phase"]}]' for p in projects]
    current=(conv.current_project or {}).get('folder')
    return gr.update(choices=choices, value=current if current in choices else None)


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


def on_autopilot_tick(state: dict):
    """「自动继续」心跳：**延时一次性**触发，跳完自己关掉。

    怎么走到这一步的（值得记）：
      · 第一版：常驻 1 秒一跳 → Gradio 每秒都显示"处理中"加载指示，用户看到的是
        **界面一直在弹** ✗（宇凯报的就是这个）
      · 现在：Timer 平时 inactive；布防时由布防方打开（value=delay 秒），
        到点跳**一次** → 到这里判断该不该动手 → 无论结果如何都把自己关掉。
        所以每次布防只有 1 个事件，空闲时 0 个事件。
    输出元数 = 1(state) + 11(UI) + 1(auto_timer)，timer 用来关自己。
    """
    if not (state or {}).get("auto_deadline"):
        yield (state, *[gr.update() for _ in range(14)], gr.Timer(active=False))
        return
    due, why = conv.autopilot_due(state)
    if not due:
        # 还没到期（例如用户把 delay 配置改大了，而 Timer 仍按旧值跳）→ 继续等，
        # 但把 Timer 关掉，避免它按 1 秒/旧周期反复触发把界面闪花
        print(f"[DSH] 自动继续未到期：{why} → 心跳休眠")
        yield (state, *[gr.update() for _ in range(14)], gr.Timer(active=False))
        return
    # 到点：先明确告诉用户发生了什么（不能默默开始烧 GPU）
    yield (state, *_update_ui_with_note(state, "⏱ 没有修改需求，自动开始建模（快速档，约 2-3 分钟）…"),
           gr.Timer(active=False))
    res = conv.autopilot_fire(state)
    st = res.get("project") or state
    reply = res.get("reply") or "已自动建模完成"
    yield (st, *_update_ui_with_note(st, reply, res.get("glb")), gr.Timer(active=False))


def _update_ui(state: dict, glb_override: str = None, ring: str = None):
    """返回 13 个值：chat, hero, viewer, 6 个按钮, sidebar, history, 环形进度条, STL 文件卡片。
    第 12/13 个是本轮加的：进度环、以及**按当前组状态**决定的 STL 下载卡片
    （后者必须在这里返回 —— 否则换组后它仍挂着上一组的文件，用户会说"点新建对话会串"）。
    改这里务必同步 ui_outputs。"""
    phase = state.get("phase", "empty")
    conv_list = state.get("conversation", [])
    chat = _chat_value(conv_list)
    btns = _buttons_for_phase(phase, state)
    # 欢迎页只在「还没有任何对话」时显示
    hero = gr.update(visible=False)
    # 3D 查看器：只在「这一组真的产出了模型」时展示。
    # 优先级：显式 override（刚建模完，模型已归到归档组）→ 本项目 glb_path。
    # 2026-09-22 修：不再回退到 last_glb —— 那会把上一组的模型带进新组，
    # 用户一发消息（新组还没建任何模型）就弹出展示框。
    glb = glb_override or state.get("glb_path") or ""
    has_glb = bool(glb) and Path(glb).exists()
    viewer = gr.update(value=glb if has_glb else None, visible=has_glb)
    # 2026-09-22：去掉候选图 gallery（图已在对话气泡里内嵌显示，gallery 是重复的）
    stl_path = state.get("stl_path") or ""
    stl_ok = bool(stl_path) and Path(stl_path).exists()
    _vals = (
        chat,
        hero,
        viewer,
        btns["refine"], btns["gen"], btns["edit"], btns["model"], btns["new"], btns["stl"], btns["adopt"],
        build_sidebar(state),
        refresh_history(),
        ring if ring is not None else ring_html(""),      # 第 12 个：环形进度条（空闲时留白）
        # 第 13 个：STL 文件卡片 —— 只显示**当前组**的 STL。没导出过就不画框
        # （gr.File 即使 value=None 也会画空框，用户会觉得"这东西一直在那里" ✗）
        gr.update(value=stl_path if stl_ok else None, visible=stl_ok),
    )
    _uic.assert_len((None, None) + _vals, with_msg=True)   # 契约：14 个 UI 值
    return _vals


# ══════════════════════════════════════════════════════════════════
# 能力路由执行（对话里说"绑骨骼/上色/精修/做个走路动画"直接干活）
# ══════════════════════════════════════════════════════════════════

_CAP_LABEL = {"rig": "骨骼绑定", "paint": "贴图", "refine": "精修", "motion": "动画"}
_CAP_ETA = {"rig": "约 40 秒～1 分钟", "paint": "约 8～20 分钟",
            "refine": "约 1 分钟", "motion": "约 15 秒"}


def _cap_reply(state: dict, text: str, *, ring: str = "") -> tuple:
    """往对话里追加一条助手回复并返回 on_submit 需要的输出元组。"""
    try:
        conv._append_conversation(state, "assistant", "", ai_reply=text)
        pm.save_project(state)
    except Exception:
        pass
    return ("", state, *_update_ui(state, ring=ring or None))


def _run_capability(cap: dict, state: dict):
    """执行一次能力调用（generator，形状与 on_submit 一致：("", state, *_update_ui)）。"""
    from backend import capability_ui as cui

    action = cap["action"]
    label = _CAP_LABEL.get(action, action)
    src = cap.get("input") or ""
    params = cap.get("params") or {}

    yield _cap_reply(state, f"🔧 开始{label}（{cap.get('note') or ''}）—— 预计{_CAP_ETA.get(action, '一会儿')}，"
                            f"跑完我把产物放进「我的资产」并在这里给你路径。",
                     ring=ring_html("model"))

    t0 = time.time()
    path, msg = (None, "未执行")
    try:
        if action == "rig":
            path, msg = cui.do_rig(src, params.get("tier", "template"), "auto")
        elif action == "paint":
            image = params.get("image") or ""
            if not image:
                yield _cap_reply(state, "上色需要一张参考图。先上传参考图（或先生成一张图）再说「上色」。")
                return
            path, msg = cui.do_paint(src, image, "快速档（预览，约 8 分钟）" if params.get("fast")
                                     else "完整档（6 视角 · 约 20 分钟）")
        elif action == "refine":
            image = params.get("image") or ""
            if not image:
                yield _cap_reply(state, "精修需要一张参考图（用来对细节）。先上传或生成一张图再说「精修」。")
                return
            path, msg = cui.do_refine(image, src, int(params.get("steps", 4)))
        elif action == "motion":
            bvh = params.get("bvh") or ""
            name = Path(bvh).name
            path, msg = cui.do_motion(name, False)
        else:
            yield _cap_reply(state, f"不认识的能力：{action}")
            return
    except Exception as exc:
        _register_report(action, state, exc)
        yield _cap_reply(state, f"✗ {label}失败：{type(exc).__name__}: {str(exc)[:200]}\n"
                                f"（想上报就跑 `python tools/report.py` 生成诊断包）")
        return

    ok = bool(path) and Path(str(path)).is_file()
    el = time.time() - t0
    if not ok:
        _register_report(action, state, msg)
        yield _cap_reply(state, f"✗ {label}没成功（{el:.0f}s）：{str(msg)[:240]}")
        return

    # ── 登记资产 + 更新作品状态 ──
    kind = {"rig": "rigged", "paint": "painted", "refine": "refined", "motion": "motion"}[action]
    metrics = _mesh_metrics(path)
    entry = {}
    try:
        entry = asset_store.register(
            path, kind, title=f"{Path(path).stem}", params=params,
            source=f"对话 · {label}", metrics=metrics)
    except Exception:
        pass

    try:
        if action in ("rig", "paint", "refine"):
            state["glb_path"] = str(path)
            state["phase"] = "3d"
        if action == "rig":
            state["rigged_path"] = str(path)
        if action == "motion":
            state["motion_path"] = str(path)
        if action == "paint":
            state["painted_path"] = str(path)
    except Exception:
        pass

    detail = " · ".join(x for x in (
        f"{metrics.get('faces'):,} 面" if metrics.get("faces") else "",
        "水密" if metrics.get("watertight") else "",
        f"{metrics.get('textures')} 贴图" if metrics.get("textures") else "",
        f"{metrics.get('joints')} 关节" if metrics.get("joints") else "",
        f"{metrics.get('animations')} 段动画" if metrics.get("animations") else "",
    ) if x)

    reply = (f"✅ {label}完成（{el:.0f}s）\n"
             f"· 产物：`{path}`\n"
             + (f"· 指标：{detail}\n" if detail else "")
             + (f"· 资产编号：`{entry.get('id')}`（已放进「我的资产」）" if entry.get("id") else "")
             + f"\n· {str(msg)[:160]}")
    yield _cap_reply(state, reply, ring=ring_html("model", el, done=True))


def _mesh_metrics(path) -> dict:
    """给资产库用的体检：面数/水密/贴图/关节/动画（失败就空着，不影响主流程）。"""
    out = {}
    try:
        import json as _json
        import struct as _struct

        p = Path(path)
        if p.suffix.lower() == ".glb":
            raw = p.read_bytes()
            clen, ctype = _struct.unpack("<II", raw[12:20])
            doc = _json.loads(raw[20:20 + clen].decode("utf-8"))
            out["textures"] = len(doc.get("textures") or [])
            out["joints"] = sum(len(s.get("joints") or []) for s in (doc.get("skins") or []))
            out["animations"] = len(doc.get("animations") or [])
    except Exception:
        pass
    try:
        import trimesh
        m = trimesh.load(str(path), force="mesh")
        out["faces"] = int(len(m.faces))
        out["watertight"] = bool(m.is_watertight)
    except Exception:
        pass
    return out


def _register_report(action: str, state: dict, err) -> None:
    """把失败写进 logs/capability-failures.jsonl，诊断包会带上。

    为什么不留到"用户来报"：开源项目里 90% 的失败用户根本不会说，
    下次有人报同类问题时我们能直接看到历史。
    """
    try:
        import json as _json
        p = Path(__file__).parent / "logs" / "capability-failures.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action,
               "error": str(err)[:600], "version": (Path(__file__).parent / "VERSION")
               .read_text(encoding="utf-8").strip() if (Path(__file__).parent / "VERSION").is_file() else "",
               "project": (state or {}).get("folder", "")}
        with p.open("a", encoding="utf-8") as f:
            f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════
# 布局
# ══════════════════════════════════════════════════════════════════
def build():
    initial = conv.current_project
    initial_msg = conv.get_initial_message()
    projects = conv.list_projects()
    hist_choices = [p["folder"] for p in projects]
    # 根据初始阶段设置按钮初始可见性
    _init_btns = _buttons_for_phase(initial.get("phase", "empty"), initial)
    # 初始就有 GLB（打开历史项目）→ 直接展示
    _init_glb = initial.get("glb_path", "") or ""
    _init_glb_ok = bool(_init_glb) and Path(_init_glb).exists()
    _init_stl = initial.get('stl_path') or ''
    _init_stl_ok = bool(_init_stl) and Path(_init_stl).is_file()

    # 2026-11-29：服务重启后，卡在 generating/3d 的项目要能重试
    _recovered_init = ""
    try:
        from backend.state_recovery import recover_stale_phase
        _fixed, _note = recover_stale_phase(initial)
        if _note:
            initial = _fixed
            pm.save_project(initial)
            _recovered_init = _note
            print(f"[DSH] ♻️ {_note}（phase -> {initial.get('phase')}）")
    except Exception as _e:
        print(f"[DSH] 状态恢复跳过：{_e!r}")

    with gr.Blocks(title="铸想 ForgeForm", css=CSS,
                   theme=THEME, js=THEME_JS) as app:
        state = gr.State(initial)

        # ── 顶部导航条 ──────────────────────────────────
        with gr.Row(elem_classes="navbar"):
            gr.HTML(
                '<div class="nav-logo"><span class="dot"></span>铸想</div>'
            )
            history_dd = gr.Dropdown(
                choices=hist_choices,
                value=initial.get("folder", ""),
                label="",
                elem_id="history_dd",
                show_label=False,
                scale=2,
                min_width=220,
            )
            btn_new_top = gr.Button("➕ 新建作品", variant="secondary", scale=1, min_width=96)

        # ── 主体：左侧对话区（宽）+ 右侧侧边栏（窄）────
        with gr.Row(elem_classes="main-wrap"):
            # 对话区（宽，占主视觉）
            # 左列：产物库（常驻）。所有能力产物自动入库，点「打开」直接进查看器
            with gr.Column(scale=2, min_width=236, elem_classes="asset-col"):
                asset_side = gr.HTML(asset_ui.sidebar_html(), elem_id="asset_side")
                asset_pick = gr.Dropdown(choices=asset_ui.choices(), value=None,
                                         label="", show_label=False,
                                         container=False, elem_id="asset_pick")
                with gr.Row(elem_classes="asset-actions"):
                    asset_refresh = gr.Button("刷新", size="sm", elem_id="asset_refresh")
                    asset_open = gr.Button("打开选中", size="sm", variant="secondary",
                                           elem_id="asset_open")
                # 产物操作（2026-11-28）：删除 / 引用 / 改一版
                with gr.Row(elem_classes="asset-actions"):
                    asset_del = gr.Button("删除", size="sm", variant="stop", elem_id="asset_del")
                    asset_ref = gr.Button("引用", size="sm", variant="secondary", elem_id="asset_ref")
                    asset_rev = gr.Button("改一版", size="sm", variant="secondary", elem_id="asset_rev")
                asset_msg = gr.Markdown("", elem_id="asset_msg")
            with gr.Column(scale=7, min_width=300, elem_classes="chat-col"):
                # 首屏环境提示（缺模型/缺 ComfyUI 时把"该跑哪条命令"直接写在页面上）
                try:
                    from backend import setup_hint as _setup_hint
                    _hint = _setup_hint.banner_html()
                except Exception:
                    _hint = ""
                setup_bar = gr.HTML(_hint, elem_id="setup_hint", visible=bool(_hint))

                # 欢迎页（空对话时显示）
                hero = gr.HTML(HERO_HTML, visible=False,
                               elem_classes="hero-block")

                chatbot = gr.Chatbot(
                    label="",
                    value=_chat_value(initial.get('conversation') or []) or [[None, initial_msg]],
                    show_label=False,
                    elem_id="chatbox",
                    height=560,
                )

                # Keep message entry directly beside the conversation, even with a 3D preview.
                with gr.Row(elem_classes="input-row input-row-chat"):
                    msg = gr.Textbox(placeholder="描述你想创作的物品…", lines=1, max_lines=6,
                                     scale=8, min_width=120, elem_id="chat_input",
                                     show_label=False, container=False)
                    send = gr.Button("发送", variant="primary", scale=0, min_width=76, elem_id="send_btn")
                with gr.Group(elem_classes="reference-panel"):
                    with gr.Row(elem_classes="reference-header"):
                        gr.HTML('<div class="reference-title"><strong>参考图建模</strong><span>上传后自动清理背景，也可以先按提示修改。</span></div>')
                        ref_up = gr.UploadButton("上传图片", file_types=["image"],
                                                 size="sm", scale=0, min_width=112, elem_id="ref_up")
                        btn_model = gr.Button("生成 3D", variant="primary", scale=0, min_width=104,
                                              visible=_init_btns["model"]["visible"], elem_id="btn_model")
                    with gr.Row(elem_classes="input-row input-row-upload"):
                        edit_prompt = gr.Textbox(
                            placeholder="可选：例如给主体加一对翅膀，保留原有姿势", lines=1,
                            scale=8, min_width=120, show_label=False, container=False,
                            elem_id="edit_prompt")
                        # 2026-11-29：动作条里已有「✏️ 修改图片」，这里不再重复
                        btn_edit_submit = gr.Button("修改图片", variant="secondary",
                                                    scale=0, min_width=96, elem_id="btn_edit_submit",
                                                    visible=False)

                # 动作按钮行（对话里紧跟的交互按键，初始按阶段显示）
                with gr.Row(elem_classes="action-bar"):
                    btn_refine = gr.Button("✨ 继续细化", variant="secondary", visible=_init_btns["refine"]["visible"], elem_id="btn_refine")
                    btn_gen = gr.Button("🎨 生成图片", variant="primary", visible=_init_btns["gen"]["visible"], elem_id="btn_gen")
                    btn_edit = gr.Button("✏️ 修改图片", variant="secondary", visible=_init_btns["edit"]["visible"], elem_id="btn_edit")
                    btn_new = gr.Button("➕ 新建作品", variant="secondary", visible=_init_btns["new"]["visible"], elem_id="btn_new")
                    btn_stl = gr.Button("📦 导出 STL", variant="secondary", visible=_init_btns["stl"]["visible"], elem_id="btn_stl")
                    # 「🎯 采用为参考图」：联网找图后必须确认 → 端到端 bug A 修
                    btn_adopt = gr.Button("🎯 采用为参考图", variant="primary",
                                         visible=_init_btns.get("adopt", {"visible": False})["visible"],
                                         elem_id="btn_adopt")

                # 3D 查看器（旧版同款 gr.Model3D，v3 改版漏移植）：
                # 建模完成后在这里展示 GLB，可拖动旋转/缩放
                viewer = gr.Model3D(
                    label="🧊 3D 模型（拖动旋转 · 滚轮缩放）",
                    value=_init_glb if _init_glb_ok else None,
                    visible=_init_glb_ok,
                    height=320,
                    elem_id="glb_viewer",
                )

                # ★ 2026-11-15：精度档一键选择。
                #   原来只能靠对话里说"高质量"来改，用户根本不知道有这个开关。
                #   现在四个档位直接点，写进 state.quality（生图）和
                #   state.auto_params.quality_3d（建模）两个位置 —— 它们本来
                #   分别被 conversation 的两条路径读。
                with gr.Row(elem_classes="quality-bar"):
                    quality_radio = gr.Radio(
                        choices=["快速", "标准", "高质量", "极致"],
                        value=initial.get("quality") or "高质量",
                        label="",
                        show_label=False,
                        container=False,
                        elem_id="quality_radio",
                    )

                # ★ 2026-11-15：模型切换。config 里有 5 个出图 + 5 个建模模型，
                #   但之前只能改 config.json —— 界面上完全没有入口。
                #   现在两个下拉直接从 config 拿候选，选了就写进 state，
                #   conversation 里的 _pick_image_model / td_key 优先读 state。
                _img_choices, _3d_choices = [], []
                _img_def, _3d_def = "", ""
                try:
                    _c = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
                    for _k, _v in ((_c.get("models") or {}).get("image") or {}).items():
                        _img_choices.append((_v.get("name") or _k, _k))
                    for _k, _v in ((_c.get("models") or {}).get("3d") or {}).items():
                        _3d_choices.append((_v.get("name") or _k, _k))
                    _img_def = ((_c.get("stages") or {}).get("image") or {}).get("default_model", "")
                    _3d_def = ((_c.get("stages") or {}).get("3d") or {}).get("default_model", "")
                    # 2026-11-28：模型管理里"设为默认"写 models.active，启动优先用它
                    _act = (_c.get("models") or {}).get("active") or {}
                    if _act.get("image"):
                        _img_def = _act["image"]
                    if _act.get("3d"):
                        _3d_def = _act["3d"]
                except Exception:
                    pass

                # ★ 2026-11-15：本机实测校准按钮。
                #   出厂包不带任何耗时样本，每台机器要跑一次自己的。
                #   装完 setup/Studio 会自动测对话；这里的按钮是给"想重新测"用的
                #   （换了显卡、换了权重、或觉得数字不对时点一下）。
                with gr.Row(elem_classes="calib-bar"):
                    btn_calib = gr.Button("📏 校准本机耗时", variant="secondary",
                                          size="sm", elem_id="btn_calib")

                with gr.Row(elem_classes="model-bar"):
                    img_model_dd = gr.Dropdown(
                        choices=_img_choices, value=initial.get("image_model") or _img_def or None,
                        label="出图模型", show_label=True, container=True,
                        elem_id="img_model_dd", scale=1)
                    model_3d_dd = gr.Dropdown(
                        choices=_3d_choices, value=initial.get("model_3d") or _3d_def or None,
                        label="建模模型", show_label=True, container=True,
                        elem_id="model_3d_dd", scale=1)

                # 环形进度条（长步骤的实测估算）。空闲时是一块留白，不占视觉。
                progress = gr.HTML(ring_html(""), elem_id="progress_ring")
                # 导出 STL 后在这里给一个可点下载/可拖进切片软件的文件卡片
                # 默认 hidden：gr.File 即使 value=None 也会画一个空框，用户会觉得"一直在那里" ✗
                # 只有当前组真有 STL 时才显示（值由 _update_ui 按 state["stl_path"] 决定）
                stl_file = gr.File(label="📦 STL 文件（下载 / 拖进 Bambu）", value=_init_stl if _init_stl_ok else None,
                                   visible=_init_stl_ok, elem_id="stl_file")

                # 「自动继续」心跳：**默认不跳**（active=False）。
                # 2026-09-23 踩坑：一开始写成常驻 active=True + 1 秒一跳，结果 Gradio 每秒
                # 都在这个事件上显示"处理中"加载指示，用户在页面上看到的就是**一直在弹** ✗。
                # 现在只有"图片就绪、布防生效"那几秒里才由布防方打开，跳完立刻自己关掉。
                # 延时一次性心跳：value = 配置里的等待秒数（布防后跳一次就自关）。
                # 绝不能用常驻 1 秒一跳 —— Gradio 会为每个事件显示"处理中"，界面看着一直在弹 ✗
                auto_timer = gr.Timer(value=float(conv.autopilot_cfg()["delay_sec"]), active=False)

            # 侧边栏（窄）
            with gr.Column(scale=3, min_width=260, elem_classes="side-col"):
                sidebar = gr.HTML(build_sidebar(initial), elem_id="sidebar")

                # ── 模型管理（2026-11-28）：单独下载 / 切换默认 / 删除 ──
                with gr.Group(elem_classes="model-mgmt"):
                    from backend import model_ui as _model_ui
                    _mm_choices = _model_ui.choices()
                    model_mgmt_html = gr.HTML(_model_ui.panel_html(), elem_id="model_mgmt")
                    model_mgmt_dd = gr.Dropdown(choices=_mm_choices, value=(_mm_choices or [None])[0],
                                                 label="", show_label=False, container=False,
                                                 elem_id="model_mgmt_dd")
                    with gr.Row(elem_classes="model-mgmt-actions"):
                        model_mgmt_use = gr.Button("设为默认", size="sm", variant="secondary")
                        model_mgmt_dl = gr.Button("下载", size="sm", variant="secondary")
                        model_mgmt_del = gr.Button("删除", size="sm", variant="stop")
                    model_mgmt_msg = gr.Markdown("", elem_id="model_mgmt_msg")

        # ★ 2026-11-27：五项能力工作台挪到主区下方 —— 放在对话上方会让
        #   首屏变成"三个折叠面板 + 对话框"，而且和产物库重复（产物都进左列了）。
        from backend.capability_ui import render as render_capabilities
        render_capabilities()

        # ── 事件绑定 ──────────────────────────────────────
        # 12 个：chat, hero, viewer, 6 按钮, sidebar, history, **进度环**
        # （改这里必须同步 _update_ui 的返回值元数）
        # 14 个：chat, hero, viewer, 7 按钮, sidebar, history, 进度环, STL 文件卡片
        # 「🎯 采用」是 selecting 阶段新加的（联网找图后用户必须确认 → 端到端 bug A 修）
        ui_outputs = [chatbot, hero, viewer, btn_refine, btn_gen, btn_edit, btn_model, btn_new,
                      btn_stl, btn_adopt, sidebar, history_dd, progress, stl_file]

        quality_radio.change(fn=on_quality_change, inputs=[quality_radio, state],
                         outputs=[state, sidebar])

        btn_calib.click(fn=on_calibrate, inputs=[state],
                        outputs=[sidebar, msg])

        img_model_dd.change(fn=on_model_change, inputs=[img_model_dd, model_3d_dd, state],
                        outputs=[state, sidebar])
        model_3d_dd.change(fn=on_model_change, inputs=[img_model_dd, model_3d_dd, state],
                       outputs=[state, sidebar])

        send.click(fn=on_submit, inputs=[msg, state], outputs=[msg, state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer])
        msg.submit(fn=on_submit, inputs=[msg, state], outputs=[msg, state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer])

        # 上传参考图：直接进"已选图"状态（phase=selecting）→ 点生成建模就按它建模
        ref_up.upload(fn=on_reference_uploaded, inputs=[ref_up, state],
                      outputs=[state] + ui_outputs)

        # 上传图片 + 提示词 → 改图；不自动建模
        btn_edit_submit.click(fn=on_upload_and_edit, inputs=[ref_up, edit_prompt, state],
                              outputs=[state] + ui_outputs)

        # 2026-09-25：去掉了「🌐 联网找」入口（界面精简）——
        # 想联网找就点 🖼 上传按钮旁边的"联网找"提示（todo）。

        # 联网找图后让用户确认"是不是想要这张" → 才标为 ref_upload
        btn_adopt.click(fn=on_adopt_as_reference, inputs=[state],
                        outputs=[state] + ui_outputs)

        # 「自动继续」心跳接线：outputs = state + 11 个 UI + timer（timer 让心跳能关自己）。
        # 布防方（on_submit / on_btn_generate）负责把它打开，所以那两个事件也要带 timer 输出。
        auto_timer.tick(fn=on_autopilot_tick, inputs=[state], outputs=[state] + ui_outputs + [auto_timer])

        # 用户一开始打字就取消「自动继续」（"5 秒内没有输入修改需求"里的"输入"）
        # trigger_mode="always_last"：打字停下后才发一次（每次按键都发会让界面一直闪 ✗）
        msg.input(fn=on_typing, inputs=[state], outputs=[state, auto_timer],
                  trigger_mode="always_last")

        btn_refine.click(fn=on_btn_refine, inputs=[state], outputs=[state] + ui_outputs)
        # generator 事件：outputs 需含 state + 所有 UI
        btn_gen.click(fn=on_btn_generate, inputs=[state], outputs=[state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer])   # 生图后会布防
        btn_edit.click(fn=on_btn_edit, inputs=[state], outputs=[state] + ui_outputs)
        btn_model.click(fn=on_btn_model, inputs=[state], outputs=[state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer])   # 已取消 → 心跳关掉
        btn_stl.click(fn=on_btn_export_stl, inputs=[state], outputs=[state] + ui_outputs)
        btn_new.click(fn=on_btn_new, inputs=[state], outputs=[state] + ui_outputs)
        btn_new_top.click(fn=on_btn_new, inputs=[state], outputs=[state] + ui_outputs)

        # ── 产物库：刷新 / 打开 ─────────────────────────────
        def _asset_refresh():
            return asset_ui.sidebar_html(), gr.update(choices=asset_ui.choices())

        def _asset_open(path):
            if not path:
                return gr.update()
            return gr.update(value=path, visible=True)

        asset_refresh.click(_asset_refresh, outputs=[asset_side, asset_pick],
                            api_name="asset_refresh")
        asset_open.click(_asset_open, inputs=[asset_pick], outputs=[viewer],
                         api_name="asset_open")


        history_dd.input(fn=on_switch_project, inputs=[history_dd], outputs=[state]).then(
            fn=_update_ui, inputs=[state], outputs=ui_outputs).then(
            fn=lambda s: (s.get("quality") or "高质量", s.get("image_model") or _img_def or None,
                          s.get("model_3d") or _3d_def or None),
            inputs=[state], outputs=[quality_radio, img_model_dd, model_3d_dd])

    return app


def register_model_manager(sa) -> None:
    """本地模型管理接口（2026-11-28）：列出 / 切换 / 删除 / 下载单个模型。

    这些操作会动磁盘，必须带 X-Ops-Token（与 model-library 的删除同一套）；
    只读的 /models 列表放开。
    """
    import os
    import secrets

    from fastapi import Header, HTTPException
    from backend import model_manager as mm

    _token = (os.environ.get("DSH_OPS_TOKEN") or "").strip()

    def _need_token(value: str | None) -> None:
        if not _token or not value or not secrets.compare_digest(value, _token):
            raise HTTPException(status_code=403, detail="需要有效的 X-Ops-Token（DSH_OPS_TOKEN）")

    @sa.get("/models")
    def _models():
        return {"models": mm.list_models(), "usage": mm.usage()}

    @sa.post("/models/switch")
    def _models_switch(payload: dict, x_ops_token: str | None = Header(default=None)):
        _need_token(x_ops_token)
        try:
            return mm.switch(str(payload.get("kind")), str(payload.get("key")))
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @sa.delete("/models/{kind}/{key}")
    def _models_delete(kind: str, key: str, x_ops_token: str | None = Header(default=None)):
        _need_token(x_ops_token)
        r = mm.delete(kind, key)
        if not r.get("ok"):
            raise HTTPException(status_code=400, detail=r.get("error"))
        return r

    @sa.post("/models/download")
    def _models_download(payload: dict, x_ops_token: str | None = Header(default=None)):
        """单个模型的下载：映射到 bootstrap 套件（同步执行，大文件建议后台）。"""
        _need_token(x_ops_token)
        import subprocess
        import sys
        kind, key = str(payload.get("kind")), str(payload.get("key"))
        suite = {"image": "image", "3d": "direct"}.get(kind)
        if suite is None:
            raise HTTPException(status_code=400, detail=f"不支持的 kind: {kind}")
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "tools" / "bootstrap_models.py"),
                               "--only", suite], capture_output=True, text=True, timeout=7200)
        return {"ok": proc.returncode == 0, "suite": suite,
                "tail": (proc.stdout or "")[-800:]}


def register_model_library(sa) -> None:
    """把 backend/model_library 挂到 FastAPI（2026-10-19：替掉原来的占位路由）。

    读写分离：
      · 浏览 / 预览 / 下载：公开 —— 本来就只是本机产物；
      · 发布 / 删除：必须带 `X-Ops-Token`（= DSH_OPS_TOKEN）——
        发布能把**任意本地文件**复制进库，删除会真删文件，不能匿名开放。
    """
    from fastapi import Header, HTTPException
    from fastapi.responses import FileResponse, HTMLResponse
    from backend import model_library as ml
    import os
    import secrets

    _token = (os.environ.get("DSH_OPS_TOKEN") or "").strip()

    def _need_token(value: str | None) -> None:
        # 没配 token 就一律拒绝（而不是"没配就放行"）
        if not _token or not value or not secrets.compare_digest(value, _token):
            raise HTTPException(status_code=403, detail="需要有效的 X-Ops-Token（DSH_OPS_TOKEN）")

    def _media_type(path: str) -> str:
        return {
            "stl": "model/stl",
            "glb": "model/gltf-binary",
            "gltf": "model/gltf+json",
        }.get(Path(path).suffix.lower().lstrip("."), "application/octet-stream")

    @sa.get("/model-library", response_class=HTMLResponse)
    def _ml_index():
        return ml.render_library_html(ml.list_models(limit=200), ml.get_stats())

    @sa.get("/model-library/preview/{model_id}", response_class=HTMLResponse)
    def _ml_preview(model_id: str):
        m = ml.get_model(model_id)
        if not m:
            raise HTTPException(status_code=404, detail="模型不存在")
        ml.increment_views(model_id)
        return ml.render_preview_html(m)

    @sa.get("/model-library/file/{model_id}")
    def _ml_file(model_id: str):
        m = ml.get_model(model_id)
        if not m or not Path(m["file_path"]).is_file():
            raise HTTPException(status_code=404, detail="模型文件不存在")
        return FileResponse(m["file_path"], media_type=_media_type(m["file_path"]))

    @sa.get("/model-library/download/{model_id}")
    def _ml_download(model_id: str):
        m = ml.get_model(model_id)
        if not m or not Path(m["file_path"]).is_file():
            raise HTTPException(status_code=404, detail="模型文件不存在")
        ml.increment_dls(model_id)
        return FileResponse(
            m["file_path"],
            media_type=_media_type(m["file_path"]),
            filename=Path(m["file_path"]).name,
        )

    @sa.post("/model-library/publish")
    def _ml_publish(
        payload: dict,
        x_ops_token: str | None = Header(default=None, alias="X-Ops-Token"),
    ):
        _need_token(x_ops_token)
        body = payload or {}
        res = ml.publish(
            body.get("file_path") or "",
            name=body.get("name") or "",
            prompt=body.get("prompt") or "",
            description=body.get("description") or "",
            tags=body.get("tags") or "",
        )
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error") or "发布失败")
        return res

    @sa.delete("/model-library/{model_id}")
    def _ml_delete(
        model_id: str,
        x_ops_token: str | None = Header(default=None, alias="X-Ops-Token"),
    ):
        _need_token(x_ops_token)
        if not ml.delete_model(model_id):
            raise HTTPException(status_code=404, detail="模型不存在")
        return {"ok": True, "id": model_id}


def _start_prewarm() -> None:
    """后台预热对话模型，修"第一次说话要等 100 秒"。

    ★ 2026-11-16 实测（巡检 S03）：首轮 105.9 秒，之后 9–12 秒。
    差的那 90 多秒全在冷启动（Strata 125B 拉进显存约 70 秒 + 首次 CUDA 上下文）。
    用户点开界面、看两行说明、打出第一句话 —— 这段时间本来可以拿来预热。

    做法：界面起来 15 秒后，在后台线程里 warm_up 一次。
    为什么不立刻做：Gradio 首屏要抢 CPU，预热也抢，挤在一起首屏会慢；
    也不在 build() 里做，因为那样会拖住 HTTP 响应。

    安全：`agent.warm_up()` 自己会检查"ComfyUI 正在生成就跳过"，
    不会把正在出图的显存抢走。
    """
    def _go() -> None:
        try:
            import time as _t
            _t.sleep(15)
            if agent.is_ready():
                print("[prewarm] 对话模型已就绪，跳过", flush=True)
                return
            _t0 = _t.time()
            ok = agent.warm_up()
            print(f"[prewarm] {'预热完成' if ok else '预热跳过'} "
                  f"{_t.time() - _t0:.0f}s", flush=True)
        except Exception as exc:
            print(f"[prewarm] 预热失败（不影响使用）: {type(exc).__name__}: {exc}",
                  flush=True)

    try:
        import threading as _th
        _th.Thread(target=_go, daemon=True, name="ff-prewarm").start()
    except Exception:
        pass


def _start_maintenance() -> None:
    """启动运行信息留存 + 定时清理。

    ★ 2026-11-15：机器运行信息（GPU/内存/CPU/磁盘）每 3 分钟落一行到
    `logs/metrics-YYYY-MM-DD.jsonl`，滚动保留 14 天（同目录的日志一起）。
    中间产物按目录定策略（outputs/* 30 天、temp 1 天）；**projects/ 永不清理**
    —— 那是用户的作品，删了只能重新生成。

    启动时先清一次（把上次跑完留下的过期文件处理掉），之后每 6 小时一次。
    """
    try:
        import threading as _th
        from backend import maintenance as _mt
        try:
            r = _mt.auto(apply=True)
            if r.get("removed"):
                print(f"[maint] 启动清理 {r['removed']} 个过期文件，"
                      f"释放 {r['total_mb']:.1f} MB", flush=True)
        except Exception as exc:
            print(f"[maint] 启动清理跳过: {type(exc).__name__}", flush=True)

        def _note() -> str:
            try:
                return (state.latest or {}).get("phase", "") if state else ""
            except Exception:
                return ""

        _mt.Sampler(minutes=3, note_fn=_note).start()

        def _loop() -> None:
            while True:
                _th.Event().wait(6 * 3600)
                try:
                    _mt.auto(apply=True)
                except Exception:
                    pass

        _th.Thread(target=_loop, daemon=True, name="ff-maint").start()
        print("[maint] 运行采样已启动（3 分钟一次，保留 14 天）", flush=True)
    except Exception as exc:
        print(f"[maint] 启动失败（不影响主线）: {type(exc).__name__}: {exc}", flush=True)


def _tee_logs() -> None:
    """把自己的输出同时写到 logs/app-YYYY-MM-DD.log。

    ★ 2026-11-18 实测：`logs/studio-app.log` 只有 **Studio 启动的子进程**才写，
    用户手工双击 `启动.bat`、或我直接在命令行跑 `python app.py` 时，日志只进控制台
    —— 关掉窗口就没了，出问题没法查（这次排查就卡在这：日志停在 10 小时前）。

    做法：把 stdout/stderr 换成 Tee，控制台照常输出，同时落一份当天文件。
    任何异常都不影响主流程。
    """
    try:
        import datetime as _dt
        import sys as _sys
        logs = ROOT / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        path = logs / f"app-{_dt.date.today():%Y-%m-%d}.log"

        class _Tee:
            def __init__(self, stream, fh):
                self.stream = stream
                self.fh = fh

            def write(self, data):
                try:
                    self.stream.write(data)
                except Exception:
                    pass
                try:
                    self.fh.write(data)
                    self.fh.flush()
                except Exception:
                    pass
                return len(data) if isinstance(data, str) else 0

            def flush(self):
                for s in (self.stream, self.fh):
                    try:
                        s.flush()
                    except Exception:
                        pass

            def isatty(self):
                return False

        fh = open(path, "a", encoding="utf-8", buffering=1)
        _sys.stdout = _Tee(_sys.stdout, fh)
        _sys.stderr = _Tee(_sys.stderr, fh)
        print(f"[log] 本次输出同时写到 {path}", flush=True)
    except Exception:
        pass


if __name__ == "__main__":
    _tee_logs()
    app = build()
    _start_maintenance()
    _start_prewarm()
    # ★ 2026-11-15：端口被占时自动换一个，而不是硬绑 7860。
    #
    # 为什么必须这一步：实测这台机器上 7860 被**旧版铸想**（AI-Workshop 的
    # foundry_ondemand.py）占着，Gradio 在 Windows 上带着 SO_REUSEADDR
    # 仍然能"启动成功"并打印 "Running on local URL: 127.0.0.1:7860"，
    # 但浏览器连过去拿到的是**旧版**的界面 —— 用户看到的现象是"新装的打不开"。
    def _port_taken(host: str, port: int) -> bool:
        """端口是否已经被别人占着。

        ★ Windows 上**不能**用 bind 来判断 —— `SO_REUSEADDR` 在那里允许
        多个 socket 绑同一个端口（和 Linux 语义相反）。实测：7860 被旧版占着，
        带 SO_REUSEADDR 的 bind 照样成功，于是换端口逻辑形同虚设。
        改用 connect：能连上就是有人。
        """
        import socket as _s
        with _s.socket(_s.AF_INET, _s.SOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex((host if host != "0.0.0.0" else "127.0.0.1", port)) == 0

    def _pick_port(preferred: int) -> int:
        host = os.environ.get("FOUNDRY_HOST", "127.0.0.1")
        for cand in [preferred] + list(range(preferred + 2, preferred + 20)):
            if cand <= 0:
                continue
            if not _port_taken(host, cand):
                return cand
        return preferred

    _want = int(os.environ.get("FOUNDRY_PORT", "7860"))
    # ★ 2026-11-16：换成"先认人再决定"。原来的逻辑只要端口能连上就换端口继续跑，
    #   于是双击两次会得到两份 app.py（7860 + 7862），各自加载一遍模型，
    #   显存被劈开 —— 用户看到"越来越慢、偶尔 OOM"，界面却一切正常。
    #   现在：占着的是**我们自己** → 不开第二份；是**别人** → 换端口。
    try:
        from backend import ports as _ports
        # 避开 Studio(7861)/API(7863) 的保留端口 —— 实测旧版 app 抢过 7861，
        # 导致 Studio 误判"创作空间在跑"直接退出。
        _r = _ports.resolve(_want, script="app.py", avoid=(7861, 7862, 7863))
        if _r["action"] == "reuse":
            print(f"[port] {_r['why']}（不重复启动，避免两份实例抢显存）", flush=True)
            print(f"[port] 请直接打开 http://127.0.0.1:{_r['port']}", flush=True)
            raise SystemExit(0)
        if _r["action"] == "fail":
            print(f"[port] {_r['why']}", flush=True)
            raise SystemExit(1)
        _port = int(_r["port"])
        if _port != _want:
            print(f"[port] {_r['why']}", flush=True)
            print(f"[port] 浏览器请打开 http://127.0.0.1:{_port}", flush=True)
    except SystemExit:
        raise
    except Exception as _e:
        print(f"[port] 端口判定失败（{type(_e).__name__}），退回旧逻辑", flush=True)
        _port = _pick_port(_want)
        if _port != _want:
            print(f"[port] {_want} 已被占用，改用 {_port}", flush=True)

    app.launch(
        server_name=os.environ.get("FOUNDRY_HOST", "127.0.0.1"),
        server_port=_port,
        share=False,
        allowed_paths=[
            str(ROOT / "outputs"),
            str(ROOT / "temp"),
            str(ROOT / "projects"),
            str(COMFYUI_DIR / "output"),
            str(COMFYUI_DIR / "input"),
        ],
        prevent_thread_lock=True,
    )
    _sa = app.server_app
    # ★ 2026-11-17 身份：launch() 之后 add_middleware 不生效（FastAPI 已启动），
    #   所以用一个**自定义路由**暴露"我是哪份安装"。ports.who_is 会先探这个。
    try:
        from backend.ports import ROOT_TAG
        _ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

        @_sa.get("/__forgeform_id")
        def _forgeform_id():
            return {"root": ROOT_TAG, "kind": "app", "version": _ver}
    except Exception as _e:
        print(f"[port] 身份路由没加上（不影响使用）: {_e}", flush=True)
    from backend.viewer_compat import register_viewer_compat
    register_viewer_compat(_sa)
    # 模型管理按钮（2026-11-28）：不参与主 outputs，避免动 11 个返回值的契约
    try:
        from backend import model_ui as _mu

        for _btn, _fn in ((model_mgmt_use, _mu.do_switch),
                          (model_mgmt_dl, _mu.do_download),
                          (model_mgmt_del, _mu.do_delete)):
            _btn.click(_fn, inputs=[model_mgmt_dd], outputs=[model_mgmt_msg]).then(
                lambda c: _mu.panel_html(c), inputs=[model_mgmt_dd], outputs=[model_mgmt_html])
    except Exception:
        pass

    # 产物操作（2026-11-28）：删除 / 引用 / 改一版
    try:
        from backend import asset_ops as _aops

        def _asset_selected(choice):
            """下拉值可能是 '标题 (id)'，也可能是产物路径（asset_ui.choices 给的是路径）。"""
            s = str(choice or "").strip()
            if not s:
                return ""
            if "(" in s and s.rstrip().endswith(")"):
                cand = s[s.rfind("(") + 1: -1].strip()
                if cand:
                    return cand
            # 路径 → 用资产库反查 id
            try:
                from backend import assets as _A
                from pathlib import Path as _P
                target = _P(s)
                for row in _A.list_assets(limit=500):
                    try:
                        if _A.absolute(row) == target:
                            return row["id"]
                    except Exception:
                        continue
            except Exception:
                pass
            return ""

        def _on_del(choice):
            aid = _asset_selected(choice)
            if not aid:
                return "先在上面选一个产物"
            ok, msg = _aops.delete(aid)
            return ("✓ " if ok else "✗ ") + msg

        def _on_ref(choice):
            aid = _asset_selected(choice)
            if not aid:
                return "先在上面选一个产物"
            ok, msg = _aops.reference(aid)
            return ("✓ 已引用：" if ok else "✗ ") + str(msg)

        def _on_rev(choice):
            aid = _asset_selected(choice)
            if not aid:
                return "先在上面选一个产物"
            d = _aops.describe(aid)
            if not d.get("ok"):
                return "✗ " + str(d.get("error"))
            return f"已选中「{d['title']}」，在对话框说一句要怎么改（例如「把手加粗」），我再出一版"

        asset_del.click(_on_del, inputs=[asset_pick], outputs=[asset_msg])
        asset_ref.click(_on_ref, inputs=[asset_pick], outputs=[asset_msg])
        asset_rev.click(_on_rev, inputs=[asset_pick], outputs=[asset_msg])
    except Exception:
        pass

    register_model_library(_sa)
    try:
        register_model_manager(_sa)
    except Exception:
        pass
    print("[DSH] 自定义路由注册完成: /model-library（列表/预览/下载 + token 保护的发布/删除）")

    # ══════════════════════════════════════════════════════════════
    # 运维接口：按对话组重跑「重出图 / 重建模」（2026-10-17 新增）
    # ══════════════════════════════════════════════════════════════
    #
    # ★ 为什么要这个接口
    #   宇凯要求："帮他们没做完的做完，做完的检查质量不好的重做"。
    #   但铸想的建模入口（on_btn_*）走 **Gradio 会话级 gr.State**，
    #   而 current_project 是**进程级全局** —— 从外部调 on_btn_* 
    #   会作用到"当前会话的当前组"，不是我们想补的那个组 ✗
    #
    #   所以这里开一个直连后端的接口：自己 load_project(组名) 拿 state，
    #   调 _do_generate_3d / 生图，全程**不碰** Gradio 的会话状态 ✓
    #
    # ★ 安全：必须带 token（环境变量 DSH_OPS_TOKEN）。
    #   没配 token 就**一律拒绝** —— 不给"忘了配就裸奔"的机会。
    #   这个接口能让任意组重新占用 GPU，绝不能匿名开放。
    import os as _os
    import secrets as _secrets
    import datetime as _datetime
    from fastapi import Header as _Header
    from fastapi.responses import JSONResponse as _JSON

    _OPS_TOKEN = (_os.environ.get("DSH_OPS_TOKEN") or "").strip()

    def _check_ops(token: str | None) -> bool:
        if not _OPS_TOKEN:
            return False            # 没配 → 不允许（而不是允许）
        return bool(token) and _secrets.compare_digest(token, _OPS_TOKEN)

    # ── 异步任务表（进程内，够用）──────────────────────────────
    #
    # ★ 为什么要异步（2026-10-17 实测踩到）
    #   菠萝那次「重出图 + 高清重绘 + 双阶段 3D」跑了约 25 分钟，
    #   我的 curl 设在 1500 秒（正好 25 分钟）→ EXIT=28 超时放弃，
    #   但**服务端其实还在跑**（后来文件确实出来了）。
    #   同步接口等长任务必然踩这个坑：调用方超时 ≠ 任务失败，
    #   很容易被误判成"失败了"去重跑一遍，白烧一次 GPU ✗
    #
    #   改成：POST 立刻返回 job_id，另开线程干活，GET 轮询进度 ✓
    #   这样无论跑多久，调用方都能安心拿结果。
    import threading as _threading
    import uuid as _uuid

    _OPS_JOBS: dict = {}
    _OPS_LOCK = _threading.Lock()

    def _ops_run(job_id: str, folder: str, regen: bool) -> None:
        import backend.project_manager as _pm2
        try:
            state = _pm2.load_project(folder)
            conv2 = globals()["conv"]
            if regen:
                with _OPS_LOCK:
                    _OPS_JOBS[job_id]["step"] = "image"
                print(f"[OPS] {job_id[:8]} 重出图: {folder}")
                r = conv2._do_generate_images(state)
                state = r.get("project", state)
                # ★★ 必须立刻取消"自动继续"定时器（2026-10-17 实测踩到）★★
                #
                #   铸想在出图后会布防一个 "N 秒后若无修改 → 自动建模" 的定时器
                #   （见 _do_generate_images 里的 arm_autopilot）。
                #   我们**紧接着自己会调 _do_generate_3d** —— 于是同一个组建模两次：
                #     实测日志出现 "3D 任务已提交: 43671b76" 之后又来 "330c708f"，
                #     两个任务在 ComfyUI 里打架，job 卡在 running/3d 二十多分钟 ✗
                #
                #   取消掉它：这条路我们自己管建模时机，不需要自动继续。
                try:
                    conv2.cancel_autopilot(state, why="运维补做：马上自己建模")
                    print(f"[OPS] {job_id[:8]} 已取消自动继续定时器（避免重复建模）")
                except Exception as _ce:
                    print(f"[OPS] ⚠️ 取消自动继续失败（继续执行）: {_ce!r}")

            with _OPS_LOCK:
                _OPS_JOBS[job_id]["step"] = "3d"
            print(f"[OPS] {job_id[:8]} 重建模: {folder}")
            r = conv2._do_generate_3d(state)
            state = r.get("project", state)

            files = sorted(_os.listdir(state.get("path") or "."))
            with _OPS_LOCK:
                _OPS_JOBS[job_id].update({
                    "state": "done",
                    "step": "finished",
                    "has_glb": "model.glb" in files,
                    "has_stl": "model.stl" in files,
                    "has_preview": "preview.png" in files,
                    "reply": str(r.get("reply", ""))[:300],
                })
        except Exception as e:
            with _OPS_LOCK:
                _OPS_JOBS[job_id].update({"state": "error", "error": f"{type(e).__name__}: {e}"})
            print(f"[OPS] ✗ {folder} 失败: {e!r}")

    @_sa.post("/ops/rebuild")
    def _ops_rebuild_start(payload: dict, x_ops_token: str = _Header(default=None)):
        """**提交**一次补做/重做，立刻返回 job_id（不等结果）。

        body: {"project": "...", "regen_image": true|false}
        → {"ok": true, "job": "abc123", "state": "running"}
        轮询：GET /ops/rebuild/<job>? 见下面
        """
        if not _check_ops(x_ops_token):
            return _JSON({"ok": False, "error": "unauthorized"}, status_code=401)

        folder = str((payload or {}).get("project") or "").strip()
        if not folder:
            return _JSON({"ok": False, "error": "missing project"}, status_code=400)

        import backend.project_manager as _pm
        try:
            _dir = _pm.PROJECTS_DIR / folder
            if not _dir.is_dir():
                return _JSON({"ok": False, "error": f"project not found: {folder}"}, status_code=404)
        except Exception as e:
            return _JSON({"ok": False, "error": f"bad project path: {e!r}"}, status_code=400)

        regen = bool((payload or {}).get("regen_image"))
        state0 = _pm.load_project(folder)
        if not regen and not state0.get("selected") and not (state0.get("candidates") or []):
            return _JSON({"ok": False, "error": "no image in project; set regen_image=true"},
                         status_code=400)

        job_id = _uuid.uuid4().hex[:12]
        with _OPS_LOCK:
            _OPS_JOBS[job_id] = {
                "state": "running", "project": folder, "step": "starting",
                "regen_image": regen,
                "created": _datetime.datetime.now().isoformat(timespec="seconds"),
            }
        _threading.Thread(target=_ops_run, args=(job_id, folder, regen), daemon=True).start()
        return _JSON({"ok": True, "job": job_id, "state": "running", "project": folder})

    @_sa.get("/ops/rebuild/{job_id}")
    def _ops_rebuild_status(job_id: str, x_ops_token: str = _Header(default=None)):
        if not _check_ops(x_ops_token):
            return _JSON({"ok": False, "error": "unauthorized"}, status_code=401)
        with _OPS_LOCK:
            job = dict(_OPS_JOBS.get(job_id) or {})
        if not job:
            return _JSON({"ok": False, "error": "unknown job"}, status_code=404)
        job["ok"] = job.get("state") != "error"
        job["job"] = job_id
        return _JSON(job)

    @_sa.get("/ops/jobs")
    def _ops_list(x_ops_token: str = _Header(default=None)):
        if not _check_ops(x_ops_token):
            return _JSON({"ok": False, "error": "unauthorized"}, status_code=401)
        with _OPS_LOCK:
            return _JSON({"ok": True, "jobs": {k: dict(v) for k, v in _OPS_JOBS.items()}})

    print("[DSH] 运维接口注册完成: POST /ops/rebuild（异步，返回 job_id）"
          " + GET /ops/rebuild/{job_id} + GET /ops/jobs"
          + ("" if _OPS_TOKEN else "（⚠️ 未配 DSH_OPS_TOKEN，该接口会一律拒绝）"))

    app.block_thread()

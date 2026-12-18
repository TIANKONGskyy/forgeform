"""铸想 ForgeForm v3 — 对话式 AI 工作流
对话确认需求 → 生图 → 对话确认/修改 → 建模（自动新建对话组）
"""
import sys, json, time, re
import json
import os
from pathlib import Path
import threading
import atexit

# Direct `python app.py` in a GBK console must not die on an emoji log line.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass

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

    2026-10-22 用户要求：铸想界面**常驻在线**，但**不加载模型**；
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
from ui.sidebar import build_sidebar  # noqa: E402  # 2026-11-29 拆出
from ui.handlers_capability import run as _cap_run  # noqa: E402
from ui.handlers_buttons import (
    on_btn_edit as _btn_edit, on_btn_export_stl as _btn_export_stl,
    on_btn_generate as _btn_generate, on_btn_model as _btn_model,
    on_btn_new as _btn_new, on_btn_refine as _btn_refine,
)  # noqa: E402
from ui.handlers_chat import submit as _chat_submit  # noqa: E402
from ui.pure import _buttons_for_phase, _chat_value, ring_html  # noqa: E402


# ══════════════════════════════════════════════════════════════════
# CSS
# ══════════════════════════════════════════════════════════════════
# 视觉系统 v2（2026-11-27）：creative.css 保留结构基础，forgeform.css 接管全部视觉
CSS = (ROOT / "ui" / "creative.css").read_text(encoding="utf-8")
CSS += "\n\n/* ── forgeform.css (v2 design system) ── */\n"
CSS += (ROOT / "ui" / "forgeform.css").read_text(encoding="utf-8")
CSS += "\n\n/* Desktop workspace layout, loaded after the visual theme. */\n"
CSS += (ROOT / "ui" / "desktop_workspace.css").read_text(encoding="utf-8")
CSS += "\n\n/* 图片工坊（2026-12-18）：新控件沿用旧创作空间配色 */\n"
CSS += (ROOT / "ui" / "image_workshop.css").read_text(encoding="utf-8")


THEME_JS = r"""() => {
  const setTheme = value => {
    const theme = value === 'light' ? 'light' : 'dark';
    document.body.dataset.ffTheme = theme;
    document.documentElement.classList.toggle('dark', theme === 'dark');
    document.body.classList.toggle('dark', theme === 'dark');
    document.documentElement.style.colorScheme = theme;
  };
  setTheme(new URLSearchParams(location.search).get('__theme'));
  // ★ 2026-12-09：并进铸想本体（用户："创作空间没有完整融入，里面有个独立的区域"）。
  //   Studio 用 iframe 嵌入时带 __embed=1，这里把 Gradio 自己的外壳（页脚、
  //   外层留白、最大宽度）去掉，只留创作区本身 —— 看起来就是一个应用，不是框里套框。
  if (new URLSearchParams(location.search).get('__embed') === '1') {
    document.body.dataset.ffEmbed = '1';
    const embedCss = document.createElement('style');
    embedCss.id = 'ff-embed-css';
    embedCss.textContent = `
      html, body { margin: 0 !important; padding: 0 !important; background: transparent !important; }
      .gradio-container { max-width: none !important; width: 100% !important; padding: 0 !important; }
      gradio-app > .gradio-container { padding-left: 0 !important; padding-right: 0 !important; }
      footer { display: none !important; }
      .contain { max-width: none !important; }
      .main-wrap { max-width: none !important; }
    `;
    document.head.appendChild(embedCss);
  }
  const assetView = new URLSearchParams(location.search).get('__view') === 'assets';
  document.body.dataset.ffView = assetView ? 'assets' : 'workspace';
  if (assetView) {
    // Gradio installs button handlers after the initial DOM appears.
    window.setTimeout(() => {
      const drawer = document.querySelector('#asset_drawer');
      const column = drawer && drawer.closest('.asset-col');
      const row = column && column.closest('.main-wrap');
      if (row) row.style.setProperty('display', 'block', 'important');
      if (column) {
        column.style.setProperty('width', '100%', 'important');
        column.style.setProperty('max-width', 'none', 'important');
      }
      const button = drawer && drawer.querySelector('button');
      if (button) button.click();
      // Gallery cards are built at app start; refresh them when Studio opens
      // the assets view so newly finished Gaussians/office artifacts show up.
      window.setTimeout(() => {
        const refresh = [...document.querySelectorAll('button')].find(b =>
          b.offsetParent !== null && b.textContent.trim() === '刷新');
        if (refresh) refresh.click();
      }, 1200);
    }, 800);
  }
  if (!window.__ffActionsBound) {
    window.__ffActionsBound = true;
    const themeButton = () => document.getElementById('ff_theme');
    const repaint = () => {
      const btn = themeButton();
      const light = document.body.dataset.ffTheme === 'light';
      const label = light ? '夜间' : '日间';
      if (btn && btn.textContent !== label) btn.textContent = label;
      if (btn) btn.setAttribute('aria-label', '切换到' + label + '主题');
    };
    if (!document.body.dataset.ffEmbed && !new URLSearchParams(location.search).has('__theme')) {
      try { setTheme(localStorage.getItem('ff-work-theme')); } catch (_) {}
    }
    document.addEventListener('click', e => {
      if (!e.target.closest('#ff_theme')) return;
      const mode = document.body.dataset.ffTheme === 'dark' ? 'light' : 'dark';
      setTheme(mode);
      try { localStorage.setItem('ff-work-theme', mode); } catch (_) {}
      repaint();
    });
    const tips = {
      send_btn:'发送当前内容，也可以按 Enter', ref_up:'从设备添加一张参考图',
      btn_gen:'使用输入框中的要求出图。多张候选需要手动选图',btn_image_only:'只生成图片，不自动建模',
      btn_model:'用当前选中的参考图生成模型',btn_work:'由铸想理解当前要求并执行工作',
      btn_stl:'按当前尺寸导出 STL 文件',btn_edit:'进入改图对话',btn_adopt:'使用这张图作为建模参考',
      history_delete:'仅删除对话，生成的文件保留',new_project_top:'开始一件新作品，保留已有项目',
      btn_calib:'测量本地对话模型的实际速度',asset_copy_file:'复制所选文件，也可按 Ctrl + Shift + C',
      asset_copy:'复制所选产物的完整路径', quick_run:'执行选中的模型处理操作'
    };
    const refreshActions = () => {
      repaint();
      for (const [id, title] of Object.entries(tips)) {
        const el = document.getElementById(id);
        if (el && !el.title) el.title = title;
      }
      const box = document.querySelector('#chat_input textarea');
      if (box && !box.hasAttribute('aria-label')) box.setAttribute('aria-label','创作要求');
    };
    let pending = false;
    new MutationObserver(() => {
      if (!pending) requestAnimationFrame(() => { pending=false; refreshActions(); });
      pending = true;
    }).observe(document.body, {childList:true,subtree:true});
    refreshActions();
    document.addEventListener('pointerover', e => {
      const input = e.target.closest('#img_model_dd, #model_3d_dd, #history_dd, #model_mgmt_dd')?.querySelector('input');
      if (input) input.title = input.value || input.placeholder;
    });
  }
  if (!window.__forgeThemeBound) {
    window.__forgeThemeBound = true;
    window.addEventListener('message', event => {
      if (event.source === window.parent && event.data && event.data.type === 'forgeform-theme') setTheme(event.data.theme);
    });
  }
  if (!window.__forgeChatScrollBound) {
    window.__forgeChatScrollBound = true;
    if (window.__forgeChatScrollTimer) { clearInterval(window.__forgeChatScrollTimer); window.__forgeChatScrollTimer = null; }
    const scrollerOf = () => {
      const box = document.getElementById('chatbox');
      if (!box) return null;
      const canScroll = e => e && e.scrollHeight > e.clientHeight + 8;
      if (canScroll(box) && getComputedStyle(box).overflowY !== 'visible') return box;
      const hit = [...box.querySelectorAll('*')].find(e => canScroll(e)
        && !['visible', 'hidden'].includes(getComputedStyle(e).overflowY));
      return hit || (canScroll(box) ? box : null);
    };
    document.addEventListener('click', event => {
      if (!event.target.closest('#chat_bottom_btn')) return;
      event.preventDefault();
      const el = scrollerOf();
      if (el) el.scrollTo({top: el.scrollHeight, behavior: 'smooth'});
    });
  }
  if (!window.__forgeClockBound) {
    window.__forgeClockBound = true;
    const updateForgeClocks = () => document.querySelectorAll('time[data-forge-start]').forEach(node => {
      const start = Number(node.dataset.forgeStart);
      if (!Number.isFinite(start)) return;
      const seconds = Math.max(0, Math.floor((Date.now() - start) / 1000));
      const pad = n => String(n).padStart(2, '0');
      node.textContent = seconds >= 3600
        ? `${pad(Math.floor(seconds / 3600))}:${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`
        : `${pad(Math.floor(seconds / 60))}:${pad(seconds % 60)}`;
    });
    setInterval(updateForgeClocks, 1000);
    updateForgeClocks();
  }
  if (!window.__forgeCopyBound) {
    window.__forgeCopyBound = true;
    const copyArtifactPath = async () => {
      const input = document.querySelector('#asset_path textarea, #asset_path input');
      const status = document.getElementById('asset_copy_status');
      const path = input && input.value;
      if (!path) { if (status) status.textContent = '请先选择产物'; return; }
      try {
        if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(path);
        else {
          const field = document.createElement('textarea');
          field.value = path; field.style.position = 'fixed'; field.style.opacity = '0';
          document.body.appendChild(field); field.select();
          const copied = document.execCommand('copy'); field.remove();
          if (!copied) throw new Error('clipboard unavailable');
        }
        if (status) status.textContent = '已复制产物路径';
      } catch (_) { if (status) status.textContent = '复制失败，请手动选择路径复制'; }
    };
    document.addEventListener('click', event => {
      if (event.target.closest('#asset_copy')) { event.preventDefault(); copyArtifactPath(); }
    });
    document.addEventListener('keydown', event => {
      if (event.ctrlKey && event.shiftKey && !event.altKey && event.key.toLowerCase() === 'c') {
        const button = document.querySelector('#asset_copy_file');
        if (button && !button.disabled) { event.preventDefault(); button.click(); }
      }
    });
  }
}"""

# ── Agent \u901a\u9053\u7684\u754c\u9762\u53cd\u9988\uff082026-12-05 M2\uff09──────────────────────────
# Agent\uff08\u6216\u6559\u7a0b\uff09\u505a\u4e8b\u65f6\uff1a\u76ee\u6807\u6309\u94ae\u547c\u5438\u63cf\u8fb9 + \u9876\u90e8\u6d6e\u5c42\u8bf4\u660e\uff1b


# Keep the activity feedback client independent from the theme handlers.
THEME_JS = THEME_JS[:-1] + "\n" + (ROOT / "ui" / "agent_ui_feedback.js").read_text(encoding="utf-8") + "\n}"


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
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [_sys.executable, "-u", str(ROOT / "tools" / "calibrate.py"), "--quick"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180)
        # Only the current probe carries ✓. The summary may contain an old median.
        import re
        sample = re.search(r"✓[^\n]*?([\d.]+)\s*tok/s", proc.stdout or "")
        if proc.returncode:
            msg = f"校准失败（退出码 {proc.returncode}），请检查本地对话服务。"
        elif not sample:
            msg = "未测到吞吐量。请检查本地对话服务是否已启动并支持计时。"
        else:
            msg = f"本次对话速度 · {sample.group(1)} tok/s"
    except subprocess.TimeoutExpired:
        msg = "校准超时，请检查本地对话服务后重试。"
    except Exception as exc:
        msg = f"校准失败：{type(exc).__name__}"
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




def _update_ui_with_note(state: dict, note: str, glb_override: str = None, ring: str = None,
                         pending_input: str = None):
    """Show transient progress and the pending user turn without persisting it twice."""
    vals = list(_update_ui(state, glb_override, ring))
    vals[0] = list(vals[0]) + [[pending_input if pending_input else None, note]]
    if pending_input:
        vals[1] = gr.update(visible=False)
    return tuple(vals)


def _run_capability(cap: dict, state: dict, manager=None):
    """薄封装 → ui/handlers_capability.run（2026-11-29 拆出）。"""
    if (cap or {}).get("action") == "image_edit":
        yield from _run_image_edit_chat(cap, state)
        return
    if (cap or {}).get("action") == "sticker_pack":
        yield from _run_sticker_pack_chat(cap, state)
        return
    from types import SimpleNamespace
    yield from _cap_run(cap, state, SimpleNamespace(
        conv=manager or ConversationManager(project=state), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note))


def on_submit(user_input: str, state: dict):
    """薄封装：逻辑在 ui/handlers_chat.py（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    manager = ConversationManager(project=state or {})
    def run_capability(cap, current):
        yield from _run_capability(cap, current, manager)
    yield from _chat_submit(user_input, state, SimpleNamespace(
        conv=manager, agent=agent, agent_enabled=agent_enabled, cap_router=cap_router,
        describer=describer, ic=ic, _update_ui=_update_ui,
        _update_ui_with_note=_update_ui_with_note, _run_capability=run_capability,
    ))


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
    """用户上传一张参考图 → 直接作为本组的"已选图"，点「生成 3D」就按它建模。

    为什么需要这一步（用户 2026-09-23："我要熊大，但图像只是给了一个卡通小熊"）：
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
        state["_ref_upload_source"] = str(Path(src).resolve())
        state.pop("_asset_reference", None)
        from backend.asset_ops import register_image
        register_image(src, source="image_upload", params={"project": state.get("folder", "")})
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


def on_upload_and_edit(file_obj, prompt: str, state: dict):
    """一次事件完成「上传参考图 + 按提示词改图」。

    站内 React 端不像 Gradio 页面那样有持久 gr.State，
    upload 和 edit 分成两个事件会丢 ref_upload；合并成一个事件最稳。
    """
    source = getattr(file_obj, "name", None) or (file_obj if isinstance(file_obj, str) else None)
    if not source or not Path(source).is_file():
        source = getattr(file_obj, "path", None)
    source = str(Path(source).resolve()) if source else ""
    if file_obj is not None and not (state or {}).get("_asset_reference") and (not (state or {}).get("ref_upload") or
                                 source != (state or {}).get("_ref_upload_source")):
        previous = (state or {}).get("ref_upload")
        for out in on_reference_uploaded(file_obj, state):
            state = out[0]
            yield out
        if not (state or {}).get("ref_upload") or state.get("ref_upload") == previous:
            return
    yield from on_edit_with_prompt(prompt, state)


def _ws_editor_inputs(editor, state: dict, workdir: Path, ts: int):
    """把 Gradio ImageEditor 的返回值整理成 (原图路径, 遮罩路径|None)。

    ImageEditor(type="numpy") 返回 {background, layers, composite}：
      · background：原图（RGB np）；
      · layers：涂抹层（RGBA np），alpha>8 即视为要重绘/消除的区域；
      · 没上传时回退到 state.selected / state.ref_upload（当前参考图）。
    """
    import numpy as np
    from PIL import Image

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    src_path = None
    mask_path = None

    def _as_image(obj):
        if isinstance(obj, Image.Image):
            return obj
        if isinstance(obj, np.ndarray):
            arr = np.asarray(obj)
            if arr.dtype != np.uint8:
                arr = np.clip(arr, 0, 255).astype(np.uint8)
            return Image.fromarray(arr)
        if isinstance(obj, (str, Path)) and Path(obj).is_file():
            return Image.open(obj)
        return None

    if isinstance(editor, dict):
        bg = _as_image(editor.get("background"))
        if bg is not None:
            bg = bg.convert("RGB")
            src_path = str(workdir / f"_ws_src_{ts}.png")
            bg.save(src_path, "PNG")
            mask = np.zeros((bg.height, bg.width), dtype=bool)
            for layer in (editor.get("layers") or []):
                li = _as_image(layer)
                if li is None:
                    continue
                arr = np.asarray(li.convert("RGBA"))
                if arr.shape[:2] != mask.shape:
                    li = li.resize((bg.width, bg.height), Image.Resampling.NEAREST)
                    arr = np.asarray(li.convert("RGBA"))
                mask |= arr[:, :, 3] > 8
            if mask.any():
                m = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
                mask_path = str(workdir / f"_ws_mask_{ts}.png")
                m.save(mask_path, "PNG")
    elif isinstance(editor, (str, Path)) and Path(editor).is_file():
        src_path = str(editor)
    if not src_path:
        for key in ("selected", "ref_upload", "ref_upload_pending"):
            p = (state or {}).get(key)
            if p and Path(p).is_file():
                src_path = str(p)
                break
    return src_path, mask_path


def on_image_workshop(mode: str, editor, prompt: str, bg_color: str, bg_img, state: dict):
    """图片工坊（旧「参考图修改」内的新增能力）：抠图 / 换背景 / 局部重绘·消除。

    输出：结果预览 + 下载 + 状态；结果同时写入当前组（设为参考图/选中图），
    因此可直接继续点「生成 3D」。旧 UI 布局与旧能力不变。
    """
    state = dict(state or {})
    try:
        if not state.get("path"):
            state = pm.create_project()
        proj = Path(state["path"])
        cdir = proj / "candidates"
        cdir.mkdir(parents=True, exist_ok=True)
        ts = int(time.time())
        mode = str(mode or "cutout")
        if mode not in ("cutout", "bg", "inpaint", "upscale"):
            raise ValueError(f"不认识的操作：{mode}")
        yield state, *_update_ui_with_note(state, "⏳ 图片工坊处理中…（本机 ComfyUI）"), None, None, "正在处理…"
        src, mask = _ws_editor_inputs(editor, state, cdir, ts)
        if not src or not Path(src).is_file():
            raise ValueError("请先在图片工坊上传原图（或先在对话里上传参考图）")
        from backend import image_workshop as iw

        label = {"cutout": "抠图", "bg": "换背景", "inpaint": "局部重绘/消除", "upscale": "高清放大"}.get(mode, mode)
        if mode == "cutout":
            actual = cdir / f"shop_cutout_{ts}.png"
            r = iw.cutout(src, actual)
            white = cdir / f"shop_cutout_{ts}_white.png"
            iw.white_preview(actual, white)
            prep, display = str(white), str(white)
            note = f"抠图完成 {r.get('elapsed', 0)}s · 透明 PNG · 前景覆盖 {float(r.get('alpha_coverage') or 0) * 100:.0f}%"
        elif mode == "bg":
            cut = cdir / f"shop_cut_{ts}.png"
            rc = iw.cutout(src, cut)
            actual = cdir / f"shop_bg_{ts}.png"
            iw.replace_background(cut, actual, color=bg_color or "#f2ede2",
                                  bg_image=(str(bg_img) if bg_img else None))
            prep = display = str(actual)
            note = f"换背景完成 · 抠图 {rc.get('elapsed', 0)}s"
        elif mode == "upscale":
            actual = cdir / f"shop_up_{ts}.png"
            r = iw.upscale(src, actual)
            prep = display = str(actual)
            note = (f"高清放大完成 {r.get('elapsed', 0)}s · "
                    f"{r.get('source_width')}×{r.get('source_height')} → {r.get('width')}×{r.get('height')}"
                    f"（RealESRGAN ×4）")
        else:
            if not mask:
                raise ValueError("局部重绘/消除：请先在图上涂抹要改的区域（红色笔刷）")
            actual = cdir / f"shop_inpaint_{ts}.png"
            text = (prompt or "").strip()
            r = iw.inpaint(src, mask, text, actual, erase=not text)
            prep = display = str(actual)
            note = (f"局部重绘完成 {r.get('elapsed', 0)}s · 遮罩 {float(r.get('mask_coverage') or 0) * 100:.1f}%"
                    + ("（留空=消除涂抹区域）" if not text else ""))
        try:
            preview = _select_prepared_reference(state, prep)
        except Exception as pe:
            state.update(selected=str(prep), ref_upload=str(prep), phase="selecting", img_stage="hd")
            preview = str(prep)
            note += f"（自动预处理跳过：{pe}）"
        from backend.asset_ops import register_image
        try:
            register_image(str(actual), source="image_workshop",
                           params={"project": state.get("folder", ""), "mode": mode, "note": note})
        except Exception:
            pass
        conv._append_conversation(state, "user", f"（图片工坊：{label}）", "")
        conv._append_conversation(state, "assistant", "", note, images=[preview])
        pm.save_project(state)
        yield state, *_update_ui_with_note(state, "✓ " + note), display, str(actual), note
    except Exception as e:
        msg = f"图片工坊失败：{e}"
        yield state, *_update_ui_with_note(state, msg), None, None, msg


def _run_sticker_pack_chat(cap: dict, state: dict):
    """对话版表情包套图（P1）：参考图 → PNG + GIF + 拼图 + ZIP。"""
    state = dict(state or {})
    try:
        if not state.get("path"):
            state = pm.create_project()
        src = cap.get("input") or ""
        if not src or not Path(src).is_file():
            raise ValueError("没有可用的参考图：先上传/生成/选中一张图")
        yield "", state, *_update_ui_with_note(state, "⏳ 正在生成表情包套图（抠图 + 合成 GIF）…")
        proj = Path(state["path"])
        outdir = proj / "stickers" / str(int(time.time()))
        from backend import sticker_pack as sp
        cap_text = (cap.get("params") or {}).get("captions") or ""
        r = sp.make_pack(src, outdir, captions=cap_text or None, title=str(state.get("folder", "")))
        prep, sheet = r["white_preview"], r["sheet"]
        try:
            preview = _select_prepared_reference(state, prep)
        except Exception as pe:
            state.update(selected=str(prep), ref_upload=str(prep), phase="selecting", img_stage="hd")
            preview = str(prep)
            r["elapsed"] = r.get("elapsed")
        try:
            from backend.asset_ops import register_image
            register_image(str(sheet), source="chat:sticker_pack",
                           params={"project": state.get("folder", ""), "count": r["count"]})
        except Exception:
            pass
        entry = {}
        try:
            from backend import assets as asset_store
            entry = asset_store.register(
                r["zip"], "sticker", title=f"{state.get('folder', '作品')} · 表情包{r['count']}张",
                params={"captions": r["captions"]}, source="对话 · 表情包", metrics={"count": r["count"]})
        except Exception:
            pass
        lines = [
            f"✅ 表情包套图完成（{r['elapsed']}s，抠图 {r.get('cutout_elapsed', '?')}s）",
            f"· {r['count']} 张透明 PNG + {r['count']} 个弹跳 GIF（512×512）",
            f"· 文字：{'、'.join(r['captions'])}",
            f"· 拼图：`{r['sheet']}`",
            f"· ZIP：`{r['zip']}`",
            (f"· 资产编号：`{entry.get('id')}`（我的资产 · 表情包）" if entry.get("id") else ""),
            "· 已设为当前参考图（白底首图）；想换文字用「模板 · 一键同款 → 表情包套图」或再说一次（默认 6 个）。",
        ]
        note = "\n".join(x for x in lines if x)
        conv._append_conversation(state, "assistant", "", note, images=[sheet])
        pm.save_project(state)
        yield "", state, *_update_ui_with_note(state, f"✓ 表情包套图完成 · {r['count']} 张 PNG + {r['count']} GIF · ZIP `{r['zip']}`")
    except Exception as exc:
        msg = f"表情包生成失败：{type(exc).__name__}: {str(exc)[:220]}"
        yield "", state, *_update_ui_with_note(state, msg)


def _run_image_edit_chat(cap: dict, state: dict):
    """对话版图片工坊（P0-4）：抠图 / 换背景；局部重绘·消除需涂抹遮罩，仍在「图片工坊」里做。"""
    state = dict(state or {})
    try:
        if not state.get("path"):
            state = pm.create_project()
        src = cap.get("input") or ""
        params = cap.get("params") or {}
        mode = params.get("mode") or "cutout"
        if not src or not Path(src).is_file():
            raise ValueError("没有可用的参考图：先上传/生成/选中一张图")
        _busy = {"bg": "⏳ 正在换背景…", "upscale": "⏳ 正在高清放大（RealESRGAN ×4）…"}.get(mode, "⏳ 正在抠图…")
        yield "", state, *_update_ui_with_note(state, _busy)
        proj = Path(state["path"])
        cdir = proj / "candidates"
        cdir.mkdir(parents=True, exist_ok=True)
        ts = int(time.time())
        from backend import image_workshop as iw
        from backend.asset_ops import register_image
        if mode == "upscale":
            out = cdir / f"chat_up_{ts}.png"
            rc = iw.upscale(src, out, max_side=int(params.get("max_side") or 2048))
            prep = display = str(out)
            note = (f"高清放大完成 · {rc.get('elapsed', 0)}s · "
                    f"{rc.get('source_width')}×{rc.get('source_height')} → {rc.get('width')}×{rc.get('height')}"
                    f"（RealESRGAN ×4）")
        elif mode == "bg":
            out = cdir / f"chat_bg_{ts}.png"
            rc = iw.cutout(src, out)
            bg = params.get("bg_color") or "#f2ede2"
            iw.replace_background(out, out, color=bg)
            prep = display = str(out)
            note = f"换背景完成 · {rc.get('elapsed', 0)}s · 背景 {bg}"
        else:
            out = cdir / f"chat_cut_{ts}.png"
            rc = iw.cutout(src, out)
            white = cdir / f"chat_cut_{ts}_white.png"
            iw.white_preview(out, white)
            prep = display = str(white)
            note = f"抠图完成 · {rc.get('elapsed', 0)}s · 透明 PNG 已保存"
        try:
            preview = _select_prepared_reference(state, prep)
        except Exception as pe:
            state.update(selected=str(prep), ref_upload=str(prep), phase="selecting", img_stage="hd")
            preview = str(prep)
            note += f"（自动预处理跳过：{pe}）"
        try:
            register_image(str(out), source="chat:image_edit",
                           params={"project": state.get("folder", ""), "mode": mode, "note": note})
        except Exception:
            pass
        conv._append_conversation(state, "assistant", "", note, images=[preview])
        pm.save_project(state)
        yield "", state, *_update_ui_with_note(state, f"✓ {note}；已设为当前参考图，可继续生成 3D")
    except Exception as exc:
        msg = f"图片处理失败：{type(exc).__name__}: {str(exc)[:220]}"
        yield "", state, *_update_ui_with_note(state, msg)


def _tpl_source_image(img, state: dict) -> str:
    """模板参考图：优先本次上传，其次当前选中/参考图。"""
    for p in (img, (state or {}).get("selected"), (state or {}).get("ref_upload")):
        if isinstance(p, (str, Path)) and str(p) and Path(str(p)).is_file():
            return str(p)
    return ""


def on_template_pick(template_id: str):
    """切换模板：更新说明 + 默认提示词 + 模板 JSON。"""
    try:
        from backend import templates as tpls
        return tpls.default_prompt(template_id), tpls.markdown(template_id), tpls.to_json(template_id)
    except Exception as exc:
        return "", f"模板加载失败：{exc}", "{}"


def _parse_tpl_params(json_text) -> dict:
    """解析模板 JSON 里的 params（也接受直接平铺 params）。"""
    raw = str(json_text or "").strip()
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except Exception as exc:
        raise ValueError(f"模板 JSON 解析失败（需合法 JSON）：{exc}")
    if not isinstance(obj, dict):
        raise ValueError("模板 JSON 需为对象（含 params）")
    p = obj.get("params") if isinstance(obj.get("params"), dict) else obj
    out = {}
    try:
        if "border" in p:
            out["border"] = max(2, min(64, int(p["border"])))
        if "bg_color" in p:
            out["bg_color"] = str(p["bg_color"])
        if "captions" in p:
            out["captions"] = p["captions"]
        if "candidates" in p:
            out["candidates"] = max(1, min(9, int(p["candidates"])))
        if "quality" in p and str(p["quality"]) in ("快速", "标准", "高质量", "极致"):
            out["quality"] = str(p["quality"])
        if "model_3d" in p:
            out["model_3d"] = str(p["model_3d"])
        if "image_model" in p:
            out["image_model"] = str(p["image_model"])
    except Exception as exc:
        raise ValueError(f"模板 JSON 参数不合法：{exc}")
    return out


def on_template_run(template_id: str, img, prompt: str, state: dict, json_text: str = ""):
    """模板 / 一键同款（P0-3；旧侧栏「模板 · 一键同款」）。

    五个模板 = 参数化工作流：
      figure    参考图 → 3D 手办（本机 Hunyuan3D）
      cutout_bg 参考图 → 透明抠图 + 浅色背景（BiRefNet + CPU）
      sticker   参考图 → 透明底 + 白描边（BiRefNet + PIL）
      product   描述 → 产品图（本机出图，仅图片）
      ornament  描述 → 出图 → 3D 摆件（本机出图 + 3D）
    输出：state + 14 项 UI + 模板状态（16 项）；结果进候选/对话/我的资产。
    """
    state = dict(state or {})
    try:
        from backend import templates as tpls
        tpl = tpls.get(template_id)
    except Exception as exc:
        yield state, *_update_ui_with_note(state, f"模板失败：{exc}"), f"模板失败：{exc}"
        return
    name = tpl["name"]
    engine = tpl["engine"]
    try:
        from backend import templates as tpls
        params = {**tpls.default_params(template_id), **_parse_tpl_params(json_text)}
    except Exception as exc:
        yield (state, *_update_ui_with_note(state, f"模板失败：{exc}"), f"模板失败：{exc}")
        return
    text = (prompt or "").strip()
    if not text and isinstance(params.get("captions"), str) and params.get("captions"):
        text = params["captions"]
    text = text or str(tpl.get("prompt") or "")
    src = _tpl_source_image(img, state)

    def _note(st, msg):
        return (st, *_update_ui_with_note(st, msg), msg)

    try:
        if not state.get("path"):
            state = pm.create_project()
        proj = Path(state["path"])
        cdir = proj / "candidates"
        cdir.mkdir(parents=True, exist_ok=True)
        ts = int(time.time())
        # 高级参数：候选数 / 画质 / 模型（由各引擎读取）
        if params.get("candidates"):
            state["preview_candidates"] = int(params["candidates"])
        if params.get("quality"):
            state["quality"] = params["quality"]
            state.setdefault("auto_params", {})["quality_3d"] = params["quality"]
        if params.get("model_3d"):
            state["model_3d"] = params["model_3d"]
        if params.get("image_model"):
            state["image_model"] = params["image_model"]

        # ── 快模板：抠图换背景 / 透明贴纸（图像工坊同源）──
        if engine in ("cutout_bg", "sticker"):
            if not src:
                raise ValueError("这个模板需要参考图：上传一张，或先在对话里上传/选中图片")
            yield _note(state, f"⏳ {name}：处理中…（{tpl.get('eta', '')}）")
            from backend import image_workshop as iw
            from backend.asset_ops import register_image
            cut = cdir / f"tpl_{engine}_{ts}_cut.png"
            rc = iw.cutout(src, cut)
            if engine == "cutout_bg":
                bgc = params.get("bg_color") or tpl.get("bg_color") or "#f2ede2"
                out = cdir / f"tpl_{engine}_{ts}.png"
                iw.replace_background(cut, out, color=bgc)
                prep = display = str(out)
                download = out
                msg = f"✓ {name}完成 · {rc.get('elapsed', 0)}s · 已设为当前参考图（可继续生成 3D）"
            else:
                out = cdir / f"tpl_sticker_{ts}.png"
                rs = iw.make_sticker(cut, out, border=int(params.get("border") or tpl.get("border") or 14))
                white = cdir / f"tpl_sticker_{ts}_white.png"
                iw.white_preview(out, white)
                prep = display = str(white)
                download = out
                msg = (f"✓ {name}完成 · {rs.get('elapsed', 0)}s · 透明底 {rs.get('width')}×{rs.get('height')} · "
                       f"白描边 {rs.get('border_px')}px")
            try:
                preview = _select_prepared_reference(state, prep)
            except Exception as pe:
                state.update(selected=str(prep), ref_upload=str(prep), phase="selecting", img_stage="hd")
                preview = str(prep)
                msg += f"（自动预处理跳过：{pe}）"
            try:
                register_image(str(download), source=f"template:{engine}",
                               params={"project": state.get("folder", ""), "template": engine, "note": msg})
            except Exception:
                pass
            conv._append_conversation(state, "user", f"（模板：{name}）", "")
            conv._append_conversation(state, "assistant", "", msg, images=[preview])
            pm.save_project(state)
            yield _note(state, msg)
            return

        # ── 表情包套图（P1；参考图 → PNG + GIF + 拼图 + ZIP）──
        if engine == "sticker_pack":
            if not src:
                raise ValueError("表情包套图需要参考图：上传一张，或先在对话里上传/选中图片")
            yield _note(state, f"⏳ {name}：抠图 + 合成 GIF…（{tpl.get('eta', '')}）")
            from backend import sticker_pack as sp
            caps_text = params.get("captions") if isinstance(params.get("captions"), str) and params.get("captions") else text
            r = sp.make_pack(src, proj / "stickers" / str(ts), captions=(caps_text or None),
                             border=int(params.get("border") or 14),
                             title=str(state.get("folder", "")))
            prep, display = r["white_preview"], r["sheet"]
            try:
                preview = _select_prepared_reference(state, prep)
            except Exception as pe:
                state.update(selected=str(prep), ref_upload=str(prep), phase="selecting", img_stage="hd")
                preview = str(prep)
            try:
                from backend.asset_ops import register_image
                register_image(str(display), source="template:sticker_pack",
                               params={"project": state.get("folder", ""), "count": r["count"]})
            except Exception:
                pass
            try:
                from backend import assets as asset_store
                asset_store.register(r["zip"], "sticker",
                                     title=f"{state.get('folder', '作品')} · 表情包{r['count']}张",
                                     params={"captions": r["captions"]}, source=f"模板 · {name}",
                                     metrics={"count": r["count"]})
            except Exception:
                pass
            msg = (f"✓ {name}完成 · {r['count']} 张 PNG + {r['count']} 个 GIF · {r['elapsed']}s · "
                   f"{'、'.join(r['captions'])} · ZIP：{r['zip']}")
            conv._append_conversation(state, "user", f"（模板：{name}）{text}", "")
            conv._append_conversation(state, "assistant", "", msg, images=[preview])
            pm.save_project(state)
            yield _note(state, msg)
            return

        # ── 出图类模板：产品图 / 3D 摆件 / 手办化 ──
        if engine in ("image", "image3d"):
            if not text:
                raise ValueError("这个模板需要提示词")
            # 模板要求从描述起新图：清掉旧选中/参考，避免走成参考图分支
            state["base_prompt"] = state["user_prompt"] = text
            state["refinements"] = []
            state["selected"] = ""
            state["ref_upload"] = ""
            state["phase"] = "confirm"
            conv._append_conversation(state, "user", f"（模板：{name}）{text}")
            msg0 = f"⏳ {name}：出图中…（{tpl.get('eta', '')}）"
            yield _note(state, msg0)
            last = None
            for row in on_btn_image_only(state, None):
                last = row
                yield (row[0], *row[1:], f"⏳ {name}：出图中…（{tpl.get('eta', '')}）")
            st = last[0] if last else state
            cands = [c for c in (st.get("candidates") or []) if c and Path(c).is_file()]
            if not cands:
                msg = f"✗ {name}没出图：请看对话里的原因（模型/显存/提示词）。"
                yield _note(st, msg)
                return
            if engine == "image":
                msg = f"✓ {name}完成 · {len(cands)} 张候选已进候选/对话/「我的资产」；点一张可继续生成 3D。"
                yield _note(st, msg)
                return
            # 3D 摆件：出图后自动选第一张 → 3D
            if not st.get("selected") or not Path(str(st.get("selected"))).is_file():
                st["selected"] = cands[0]
                st["selected_idx"] = 0
            for row in on_btn_model(st, None):
                last = row
                yield (row[0], *row[1:], f"⏳ {name}：3D 建模中…（本机 {tpl.get('eta', '')}）")
            st = last[0] if last else st
            ok = bool(st.get("glb_path") and Path(str(st["glb_path"])).is_file())
            msg = (f"✓ {name}完成 · 已出图 {len(cands)} 张并建模；3D 模型/STL 在查看器与「我的资产」。"
                   if ok else f"✗ {name}：出图完成，但 3D 建模未成功；可点「生成 3D」重试。")
            yield _note(st, msg)
            return

        # ── 手办化：参考图 → 3D ──
        if engine == "figure3d":
            if not src:
                raise ValueError("手办化需要参考图：上传一张，或先在对话里上传/选中图片")
            yield _note(state, f"⏳ {name}：准备参考图并开始 3D 建模…（{tpl.get('eta', '')}）")
            prep = _select_prepared_reference(state, src)
            conv._append_conversation(state, "user", f"（模板：{name}）{text}".strip(), "")
            last = None
            for row in on_btn_model(state, None):
                last = row
                yield (row[0], *row[1:], f"⏳ {name}：3D 建模中…（本机 {tpl.get('eta', '')}）")
            st = last[0] if last else state
            ok = bool(st.get("glb_path") and Path(str(st["glb_path"])).is_file())
            msg = (f"✓ {name}完成 · 参考图已转 3D 手办；GLB/STL 在查看器与「我的资产」。"
                   if ok else f"✗ {name}：3D 建模未成功；可点「生成 3D」重试或换一张参考图。")
            yield _note(st, msg)
            return

        raise ValueError(f"未实现的模板引擎：{engine}")
    except Exception as exc:
        msg = f"模板失败：{type(exc).__name__}: {str(exc)[:220]}"
        yield _note(state, msg)


def _me_version_update(st, note: str = ""):
    """改模/回退后的版本下拉 + 对比下拉 + 状态文本。"""
    try:
        from backend import model_edit as me
        choices, active = me.version_choices(st, ensure=False)
        status = me.status_text(st, ensure=False)
    except Exception as exc:
        choices, active, status = [], None, f"版本信息读取失败：{exc}"
    if note:
        status = f"{note}\n\n{status}"
    cmp_choices = [(lbl, vid) for lbl, vid in choices if vid != active]
    cmp_val = cmp_choices[-1][1] if cmp_choices else None
    return (gr.update(choices=choices, value=active),
            gr.update(choices=cmp_choices, value=cmp_val), status)


def _me_register_asset(st, r, op_label: str):
    """改模/回退后的模型登记进「我的资产」（失败不影响主流程）。"""
    try:
        from backend import assets as asset_store
        path = r.get("glb") or r.get("stl") or (st or {}).get("glb_path") or ""
        if path and Path(str(path)).is_file():
            m = (r.get("version") or {}).get("metrics") or {}
            asset_store.register(
                str(path), "refined",
                title=f"{(st or {}).get('folder', '作品')} · {op_label}",
                params={"op": r.get("op", ""), "version": r.get("active", "")},
                source="改模 · 版本",
                metrics={"faces": m.get("faces"), "watertight": m.get("watertight")})
    except Exception:
        pass


def on_model_edit_refresh(state: dict):
    """刷新版本列表：模型变了就重建 v001 基线。"""
    state = dict(state or {})
    try:
        from backend import model_edit as me
        choices, active = me.version_choices(state, ensure=True)
        cmp_choices = [(lbl, vid) for lbl, vid in choices if vid != active]
        return (gr.update(choices=choices, value=active),
                gr.update(choices=cmp_choices, value=(cmp_choices[-1][1] if cmp_choices else None)),
                me.status_text(state, ensure=False))
    except Exception as exc:
        return gr.update(choices=[], value=None), gr.update(choices=[], value=None), f"刷新失败：{exc}"


def on_model_edit_apply(op: str, param: str, tex, state: dict):
    """应用改模（P0-6）：尺寸/切底/减面/材质/贴图/改名 → 新版本 → 更新当前模型/查看器/STL。"""
    state = dict(state or {})
    try:
        from backend import model_edit as me
        yield state, *_update_ui_with_note(state, "⏳ 改模中…"), gr.update(), gr.update(), "正在改模…"
        r = me.apply(state, op, param, tex_path=(str(tex) if tex else None))
        st = r["state"]
        _me_register_asset(st, r, r.get("op") or "")
        pm.save_project(st)
        upd, cmp_upd, status = _me_version_update(st, f"✓ {r.get('message')}（{r.get('active')}）")
        yield st, *_update_ui_with_note(st, f"✓ {r.get('message')}"), upd, cmp_upd, status
    except Exception as exc:
        msg = f"改模失败：{type(exc).__name__}: {str(exc)[:240]}"
        yield state, *_update_ui_with_note(state, msg), gr.update(), gr.update(), msg


def on_model_edit_rollback(version_id: str, state: dict):
    """回退到所选版本。"""
    state = dict(state or {})
    try:
        from backend import model_edit as me
        yield state, *_update_ui_with_note(state, "⏳ 正在回退版本…"), gr.update(), gr.update(), "正在回退…"
        r = me.restore(state, version_id)
        st = r["state"]
        _me_register_asset(st, r, f"回退 {r.get('active')}")
        pm.save_project(st)
        upd, cmp_upd, status = _me_version_update(st, f"✓ {r.get('message')}")
        yield st, *_update_ui_with_note(st, f"✓ {r.get('message')}"), upd, cmp_upd, status
    except Exception as exc:
        msg = f"回退失败：{type(exc).__name__}: {str(exc)[:240]}"
        yield state, *_update_ui_with_note(state, msg), gr.update(), gr.update(), msg


def on_model_edit_undo(state: dict):
    """回退到上一版。"""
    state = dict(state or {})
    try:
        from backend import model_edit as me
        yield state, *_update_ui_with_note(state, "⏳ 正在回退上一版…"), gr.update(), gr.update(), "正在回退…"
        r = me.restore(state, None, previous=True)
        st = r["state"]
        _me_register_asset(st, r, f"回退 {r.get('active')}")
        pm.save_project(st)
        upd, cmp_upd, status = _me_version_update(st, f"✓ {r.get('message')}")
        yield st, *_update_ui_with_note(st, f"✓ {r.get('message')}"), upd, cmp_upd, status
    except Exception as exc:
        msg = f"回退失败：{type(exc).__name__}: {str(exc)[:240]}"
        yield state, *_update_ui_with_note(state, msg), gr.update(), gr.update(), msg


def on_model_edit_compare(version_id: str, state: dict):
    """并排对比：所选历史版本 vs 当前版本（两个 GLB + 指标差异）。"""
    try:
        from backend import model_edit as me
        r = me.compare(state, version_id)
        return r["glb_a"], r["glb_b"], r["text"]
    except Exception as exc:
        return None, None, f"对比失败：{type(exc).__name__}: {str(exc)[:220]}"


def on_edit_with_prompt(prompt: str, state: dict):
    """上传图片 + 提示词 → 按提示词改图；不自动建模，用户再点「生成 3D」。"""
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
        mode = (getattr(results[0], "metadata", None) or {}).get("edit_mode")
        edit_notice = ("本次使用 SDXL 图生图近似重绘，未指定细节可能变化，请检查预览。"
                       if mode == "sdxl_img2img" else "已按提示修改并清理图片。确认预览后可生成 3D。")
        preview = _select_prepared_reference(state, results[0].output_path)
        from backend.asset_ops import register_image
        register_image(results[0].output_path, source="image_edit",
                       params={"project": state.get("folder", ""), "instruction": text})
        conv._append_conversation(state, "user", text, "")
        conv._append_conversation(state, "assistant", "",
            edit_notice, images=[preview])
        pm.save_project(state)
        yield state, *_update_ui(state, ring=ring_html("image_512", time.time() - t0, done=True))
    except Exception as e:
        yield state, *_update_ui_with_note(state, f"改图失败：{e}")


def on_asset_revise(asset_id: str, prompt: str, state: dict):
    """按用户说明生成资产的新版本，并将结果放回当前对话。"""
    from backend import asset_ops

    state = dict(state or {})
    text = (prompt or "").strip()
    row = asset_store.get(asset_id) if asset_id else None
    if not row or not text:
        message = "请先选择产物。" if not row else "请先在图片修改框写明要改什么。"
        yield state, message, *_update_ui(state)
        return
    if not state.get("path"):
        state = pm.create_project()
    conv.cancel_autopilot(state, "用户修改资产")
    yield state, "正在按要求生成新版本，请稍候。", *_update_ui(state, ring=ring_html("image_512"))
    try:
        ok, result = asset_ops.revise(asset_id, text, model=state.get("model_3d") or "",
                                      quality=state.get("quality") or "快速")
    except Exception as exc:
        ok, result = False, str(exc)
    if not ok:
        yield state, f"✗ 修改失败：{result}", *_update_ui(state)
        return
    try:
        if row.get("kind") == "image":
            preview = _select_prepared_reference(state, result)
            state["_asset_reference"] = True
            conv._append_conversation(state, "user", text, "")
            conv._append_conversation(state, "assistant", "", "已生成图片新版本。", images=[preview])
        else:
            state.update(glb_path=result, phase="3d", stl_path="")
            conv._append_conversation(state, "user", text, "")
            conv._append_conversation(state, "assistant", "", "已生成模型新版本，可在查看器中检查。")
        pm.save_project(state)
        yield state, "✓ 新版本已生成并显示在当前对话；请检查未指定的细节。", *_update_ui(state)
    except Exception as exc:
        yield state, f"新版本已生成但无法载入对话：{exc}", *_update_ui(state)


def on_btn_refine(state: dict):
    """薄封装 → ui/handlers_buttons.on_btn_refine（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    yield from _btn_refine(state, SimpleNamespace(
        conv=ConversationManager(project=state or {}), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note,
        _default_3d_model=_default_3d_model,
    ))

def agent_dispatch(action_id: str, args: dict | None = None, *, actor: str = "agent",
                   progress=None, ctx=None):
    """UI 与 Agent 的**唯一执行入口**（人侧传 actor="human"）。"""
    from backend import agent_ui
    return agent_ui.dispatch(action_id, args, actor=actor, progress=progress, ctx=ctx)


def on_btn_generate(state: dict, progress=gr.Progress()):
    """薄封装 → ui/handlers_buttons.on_btn_generate（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    yield from _btn_generate(state, SimpleNamespace(
        conv=ConversationManager(project=state or {}), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note,
        _default_3d_model=_default_3d_model, progress=progress, agent_dispatch=agent_dispatch,
    ))


def on_btn_image_only(state: dict, progress=gr.Progress()):
    """只出图：完整走生图，但立刻取消出图后的自动建模。"""
    last = None
    for last in on_btn_generate(state, progress):
        if last[0] and last[0].get("auto_deadline"):
            ConversationManager(project=last[0]).cancel_autopilot(last[0], "只出图")
            yield last[0], *_update_ui(last[0])
        else:
            yield last


def _generate_from_input(draft, state, image_only, progress):
    """Direct generation uses the visible draft even before Enter is pressed."""
    text = (draft or "").strip()
    current = state or {}
    if text:
        from ui.handlers_buttons import _busy_note
        busy = _busy_note("生成图片")
        if busy:
            yield gr.skip(), current, *_update_ui_with_note(current, busy)
            return
        from backend.conversation import _apply_refinement, _build_prompt
        if current.get("base_prompt") or current.get("user_prompt"):
            if text != _build_prompt(current):
                _apply_refinement(current, text)
        else:
            current["base_prompt"] = current["user_prompt"] = text
        ConversationManager(project=current)._append_conversation(current, "user", text)
    handler = on_btn_image_only if image_only else on_btn_generate
    for i, row in enumerate(handler(current, progress)):
        yield ("" if text and i == 0 else gr.skip()), *row


def on_generate_draft(draft: str, state: dict, progress=gr.Progress()):
    yield from _generate_from_input(draft, state, False, progress)


def on_image_only_draft(draft: str, state: dict, progress=gr.Progress()):
    yield from _generate_from_input(draft, state, True, progress)


def on_mode_change(mode: str, state: dict):
    """顶部四模式只改行为；不重建界面，避免切模式丢上下文。"""
    state = dict(state or {})
    state["mode"] = mode or "出图"
    state.setdefault("auto_params", {})
    if mode == "出图":
        state["auto_params"]["image_only"] = True
    else:
        state["auto_params"].pop("image_only", None)
    if mode in ("对话", "出图"):
        try:
            ConversationManager(project=state).cancel_autopilot(state, "切换模式")
        except Exception:
            pass
    return state, gr.update(visible=(mode == "Agent"))


def on_forgeform_tool(command: str):
    from backend import forgeform_ops
    handlers = {"status": forgeform_ops.status, "doctor": forgeform_ops.doctor,
                "update": forgeform_ops.update, "verify": forgeform_ops.verify}
    data = handlers[command]() if command in handlers else {"error":"操作不可用"}
    if data.get("summary"):
        return data["summary"]
    body = json.dumps(data, ensure_ascii=False, indent=2)
    return f"```json\n{body[:6000]}\n```"


def on_local_tools_status():
    from backend import local_tools
    data = local_tools.local_status()
    return data.get("summary", "")


def on_local_shell(enabled: bool):
    from backend import local_tools
    r = local_tools.set_shell_enabled(bool(enabled))
    if r.get("ok"):
        return ("已开启 Agent 终端能力（高风险）。Agent 执行命令仍需 confirm=true。" if enabled
                else "已关闭 Agent 终端能力。")
    return "设置失败：" + str(r.get("error") or "未知错误")

def on_btn_model(state: dict, progress=gr.Progress()):
    """薄封装 → ui/handlers_buttons.on_btn_model（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    yield from _btn_model(state, SimpleNamespace(
        conv=ConversationManager(project=state or {}), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note,
        _default_3d_model=_default_3d_model, progress=progress, agent_dispatch=agent_dispatch,
    ))

def on_btn_export_stl(state: dict):
    """薄封装 → ui/handlers_buttons.on_btn_export_stl（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    yield from _btn_export_stl(state, SimpleNamespace(
        conv=ConversationManager(project=state or {}), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note,
        _default_3d_model=_default_3d_model, agent_dispatch=agent_dispatch,
    ))

def on_btn_edit(state: dict):
    """薄封装 → ui/handlers_buttons.on_btn_edit（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    yield from _btn_edit(state, SimpleNamespace(
        conv=ConversationManager(project=state or {}), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note,
        _default_3d_model=_default_3d_model,
    ))

def on_btn_new(state: dict):
    """薄封装 → ui/handlers_buttons.on_btn_new（2026-11-29 拆出）。"""
    from types import SimpleNamespace
    yield from _btn_new(state, SimpleNamespace(
        conv=ConversationManager(project=state or {}), _update_ui=_update_ui, _update_ui_with_note=_update_ui_with_note,
        _default_3d_model=_default_3d_model,
    ))



def arm_heartbeat(state: dict):
    """布防后打开「自动继续」心跳；没布防就保持关闭。

    单独挂到 on_submit / on_btn_generate 之后的 .then(...) —— 这样不用去改它们
    内部那一堆流式 yield 的形状（每个 yield 都要多带一个 timer 值，很容易漏 ✗）。
    空闲时绝不能让心跳开着：Gradio 会为每个 tick 事件显示"处理中"，界面就像一直在弹。
    """
    return gr.Timer(active=bool((state or {}).get("auto_deadline")))


def on_typing(state: dict):
    """用户**开始打字**就取消「自动继续」（未提交也算提要求），并关掉心跳。

    这是用户那句"5 秒内没有输入修改需求"的直接翻译：他在敲字 → 让位。
    走 save=False：每个按键都落盘会把磁盘写爆，而且刷新后布防丢失只是边缘情况。
    """
    if state and state.get("auto_deadline"):
        conv.cancel_autopilot(state, "用户正在输入", save=False)
        print("[DSH] 自动继续已取消：用户正在输入")
    return state, gr.Timer(active=False)


def on_switch_project(folder_name: str):
    if not folder_name:
        return gr.update()
    return pm.load_project(folder_name)


def _history_choices(projects):
    """Show a useful title while retaining the folder as the stable value."""
    return [(f'{(p.get("user_prompt") or "新对话")[:32]} · {p["folder"]}', p["folder"])
            for p in projects]


def refresh_history(state=None):
    projects = pm.list_projects()
    choices = _history_choices(projects)
    current=(state or {}).get('folder')
    return gr.update(choices=choices, value=current if any(value == current for _, value in choices) else None)




def on_autopilot_tick(state: dict):
    """「自动继续」心跳：**延时一次性**触发，跳完自己关掉。

    怎么走到这一步的（值得记）：
      · 第一版：常驻 1 秒一跳 → Gradio 每秒都显示"处理中"加载指示，用户看到的是
        **界面一直在弹** ✗（用户报的就是这个）
      · 现在：Timer 平时 inactive；布防时由布防方打开（value=delay 秒），
        到点跳**一次** → 到这里判断该不该动手 → 无论结果如何都把自己关掉。
        所以每次布防只有 1 个事件，空闲时 0 个事件。
    输出元数 = 1(state) + 11(UI) + 1(auto_timer)，timer 用来关自己。
    """
    if not (state or {}).get("auto_deadline"):
        yield (state, *[gr.update() for _ in range(14)], gr.Timer(active=False))
        return
    manager = ConversationManager(project=state)
    due, why = manager.autopilot_due(state)
    if not due:
        # 还没到期（例如用户把 delay 配置改大了，而 Timer 仍按旧值跳）→ 继续等，
        # 但把 Timer 关掉，避免它按 1 秒/旧周期反复触发把界面闪花
        print(f"[DSH] 自动继续未到期：{why} → 心跳休眠")
        yield (state, *[gr.update() for _ in range(14)], gr.Timer(active=False))
        return
    # 到点：先明确告诉用户发生了什么（不能默默开始烧 GPU）
    yield (state, *_update_ui_with_note(state, "⏱ 没有修改需求，自动开始建模（快速档，约 2-3 分钟）…"),
           gr.Timer(active=False))
    res = manager.autopilot_fire(state)
    st = res.get("project") or state
    reply = res.get("reply") or "已自动建模完成"
    yield (st, *_update_ui_with_note(st, reply, res.get("glb")), gr.Timer(active=False))


def _rail_ring(state: dict, ring: str = None) -> str:
    """流程轨 + 进度条。跟状态走；出错就退回进度条，不挡主流程。"""
    base = ring if ring is not None else ring_html("")
    try:
        from ui import workflow_rail
        return workflow_rail.render(state, base)
    except Exception:
        return base


def _update_ui(state: dict, glb_override: str = None, ring: str = None):
    """返回 13 个值：chat, hero, viewer, 6 个按钮, sidebar, history, 环形进度条, STL 文件卡片。
    第 12/13 个是本轮加的：进度环、以及**按当前组状态**决定的 STL 下载卡片
    （后者必须在这里返回 —— 否则换组后它仍挂着上一组的文件，用户会说"点新建对话会串"）。
    改这里务必同步 ui_outputs。"""
    phase = state.get("phase", "empty")
    conv_list = state.get("conversation", [])
    chat = _chat_value(conv_list) or [[None, conv.get_initial_message()]]
    btns = _buttons_for_phase(phase, state)
    # 欢迎页只在「还没有任何对话」时显示
    hero = gr.update(visible=False)
    # 3D 查看器：只在「这一组真的产出了模型」时展示。
    # 优先级：显式 override（刚建模完，模型已归到归档组）→ 本项目 glb_path。
    # 2026-09-22 修：不再回退到 last_glb —— 那会把上一组的模型带进新组，
    # 用户一发消息（新组还没建任何模型）就弹出展示框。
    #
    # ★★ 2026-12-08 修（P0，全员"点了没反应"）：这里和下面的 STL 卡片**只能给路径或 None**，
    #   绝对不能给 gr.update()。gradio 5.50 的 Model3D / File 没有 update 分支，
    #   postprocess 会拿 dict 去构造 FileData → TypeError，整个事件在序列化阶段失败：
    #   服务端无异常、客户端只收到半截（实测 16 个输出只到第 8 个就断），
    #   用户看到的就是"点了没反应"。详见 ui/layout.py 里 viewer 那段注释。
    glb = glb_override or state.get("glb_path") or ""
    has_glb = bool(glb) and Path(glb).exists()
    viewer = glb if has_glb else None
    # 2026-09-22：去掉候选图 gallery（图已在对话气泡里内嵌显示，gallery 是重复的）
    stl_path = state.get("stl_path") or ""
    stl_ok = bool(stl_path) and Path(stl_path).exists()
    _vals = (
        chat,
        hero,
        viewer,
        btns["refine"], btns["gen"], btns["edit"], btns["model"], btns["new"], btns["stl"], btns["adopt"],
        build_sidebar(state),
        refresh_history(state),
        _rail_ring(dict(state, glb_path=viewer or '', stl_path=stl_path if stl_ok else ''), ring),      # 第 12 个：流程轨 + 环形进度条
        # 第 13 个：STL 文件卡片 —— 只显示**当前组**的 STL。
        # ★ 同上面 viewer：gr.File 不支持 gr.update，只能给路径或 None。
        #   没导出过就给 None（不会画空框）。
        stl_path if stl_ok else None,
    )
    _uic.assert_len((None, None) + _vals, with_msg=True)   # 契约：14 个 UI 值
    return _vals


# ══════════════════════════════════════════════════════════════════
# 能力路由执行（对话里说"绑骨骼/上色/精修/做个走路动画"直接干活）
# ══════════════════════════════════════════════════════════════════











# ══════════════════════════════════════════════════════════════════
# 布局
# ══════════════════════════════════════════════════════════════════
def _heal_config() -> None:
    """启动时把「默认模型没装」这种配置修掉（2026-11-30）。"""
    try:
        from backend import config_heal
        changed = config_heal.heal(ROOT / "config.json")
        for c in changed:
            print(f"[DSH] 🔧 配置自愈：{c}")
    except Exception as e:
        print(f"[DSH] 配置自愈跳过：{e!r}")


_heal_config()


def build():
    initial = conv.current_project
    # 顶部模式条已移除：Agent 内置，对话里直接走 Agent/工具链。
    initial["mode"] = "Agent"
    initial_msg = conv.get_initial_message()
    projects = conv.list_projects()
    hist_choices = _history_choices(projects)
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

    # 状态恢复可能改变阶段，按钮应以恢复后的状态为准。
    _init_btns = _buttons_for_phase(initial.get("phase", "empty"), initial)

    # 2026-12-08：出图张数滑块的初始值 = 本组已选的 → config 默认 → 1。
    # 放在这里而不是 layout 里读 config：layout 不该知道配置从哪来。
    try:
        initial["preview_candidates"] = int(
            initial.get("preview_candidates")
            or (conv._candidate_count(initial) if hasattr(conv, "_candidate_count") else 1)
        )
    except Exception:
        initial["preview_candidates"] = 1
    initial["preview_candidates"] = max(1, min(9, int(initial["preview_candidates"])))

    # 2026-11-29：布局在 ui/layout.py，接线作为回调传进去（必须在 Blocks 上下文内）
    from ui.layout import build_layout

    def _wire(C):
        state = C["state"]
        from functools import lru_cache
        @lru_cache(maxsize=512)
        def _gallery_digest(path, size, mtime_ns):
            import hashlib
            h = hashlib.sha256()
            with Path(path).open('rb') as f:
                for block in iter(lambda: f.read(1024 * 1024), b''):
                    h.update(block)
            return h.digest()

        def _gallery_entries(gallery, indices):
            # Gradio may serve a cached copy. Compare content, not client-supplied paths.
            images, _ = asset_ui.visual_assets()
            entries = []
            for index in indices[:100]:
                if type(index) is not int or index < 0 or index >= len(images) or index >= len(gallery or []):
                    continue
                try:
                    shown = Path(gallery[index][0]).resolve()
                    source = Path(images[index][0]).resolve()
                    if not shown.is_file() or not source.is_file() or shown.stat().st_size != source.stat().st_size:
                        continue
                    if shown != source:
                        a, b = shown.stat(), source.stat()
                        if (_gallery_digest(str(shown), a.st_size, a.st_mtime_ns) !=
                                _gallery_digest(str(source), b.st_size, b.st_mtime_ns)):
                            continue
                    entries.append({'index': index, 'path': str(source), 'label': str(images[index][1] or '图片')})
                except (OSError, TypeError, IndexError):
                    continue
            return entries

        def _ui_observation(raw, current, gallery, request: gr.Request):
            from backend.agent_ui import set_ui_snapshot
            try:
                if not request or not request.session_hash or not (current or {}).get('folder'):
                    return
                obj = json.loads(raw or '{}')
                if not isinstance(obj, dict):
                    return
                allowed = {'chatbox', 'chat_input', 'send_btn', 'history_dd', 'new_project_top',
                           'btn_gen', 'btn_work', 'btn_image_only', 'btn_model', 'btn_stl', 'btn_edit', 'btn_refine', 'btn_new',
                           'quality_radio', 'img_model_dd', 'model_3d_dd', 'glb_viewer', 'stl_file',
                           'asset_drawer', 'asset_gallery', 'asset_pick', 'setup_hint', 'hw_panel'}
                ids = obj.get('elem_ids') if isinstance(obj.get('elem_ids'), list) else []
                ids = [x for x in ids[:100] if isinstance(x, str) and x in allowed]
                menus = ['library'] if obj.get('library_open') is True and 'asset_drawer' in ids else []
                set_ui_snapshot(ids, session_id=request.session_hash,
                                project_id=current['folder'], open_menus=menus, state=current)
                from backend.agent_ui.visible_assets import set_visible_assets
                indices = obj.get('gallery_indices') if isinstance(obj.get('gallery_indices'), list) else []
                set_visible_assets(request.session_hash, current['folder'],
                                   _gallery_entries(gallery, indices) if menus else [])
                ack = obj.get('quality_ack')
                if isinstance(ack, dict):
                    from backend.agent_ui import ui_queue
                    command = ui_queue.status(str(ack.get('id') or ''))
                    if (command and command['session_id'] == request.session_hash
                            and command['project_id'] == current['folder']
                            and command['action'] == 'settings.set_quality'
                            and ack.get('quality') == command['args']['quality']
                            and current.get('quality') == command['args']['quality']):
                        ui_queue.complete(command['id'], request.session_hash, current['folder'],
                                          success=True, detail='界面已显示所选画质')
                menu_ack = obj.get('menu_ack')
                if isinstance(menu_ack, dict) and menus == ['library']:
                    from backend.agent_ui import ui_queue
                    command = ui_queue.status(str(menu_ack.get('id') or ''))
                    if (command and command['session_id'] == request.session_hash
                            and command['project_id'] == current['folder']
                            and command['action'] == 'menu.open'
                            and command['args'].get('region') == 'library'):
                        ui_queue.complete(command['id'], request.session_hash, current['folder'],
                                          success=True, detail='界面已展开作品库')
                asset_ack = obj.get('asset_ack')
                if isinstance(asset_ack, dict) and menus == ['library']:
                    from backend.agent_ui import ui_queue
                    from backend.agent_ui.visible_assets import resolve_visible_asset
                    command = ui_queue.status(str(asset_ack.get('id') or ''))
                    if (command and command['session_id'] == request.session_hash
                            and command['project_id'] == current['folder']
                            and command['action'] == 'library.select'):
                        asset = resolve_visible_asset(request.session_hash, current['folder'],
                            command['args']['option_id'], _gallery_entries(gallery, indices))
                        if asset and asset_ack.get('index') == asset['index']:
                            ui_queue.complete(command['id'], request.session_hash, current['folder'],
                                              success=True, detail='作品预览已显示')
                new_ack = obj.get('new_project_ack')
                if isinstance(new_ack, dict):
                    from backend.agent_ui import ui_queue
                    command = ui_queue.status(str(new_ack.get('id') or ''))
                    if (command and command['session_id'] == request.session_hash
                            and command['action'] == 'chat.new'
                            and command.get('result_project') == current['folder']
                            and new_ack.get('project') == current['folder']):
                        ui_queue.complete_transition(command['id'], request.session_hash, current['folder'],
                                                     success=True, detail='界面已显示新对话')
            except (ValueError, TypeError, KeyError, OverflowError):
                return

        def _ui_agent_events(current, cursor, request: gr.Request):
            from backend.agent_ui import events
            import html
            if not request or not request.session_hash or not (current or {}).get('folder'):
                return gr.update(), cursor
            entries = events.since(int(cursor or 0))
            latest = max([int(e.get('seq', 0)) for e in entries] or [int(cursor or 0)])
            scoped = [e for e in entries if e.get('session_id') == request.session_hash
                      and e.get('project_id') == current['folder']]
            safe_keys = ('seq', 'kind', 'phase', 'actor', 'region', 'action', 'elem', 'label', 'ok', 'duration_s')
            clean = [{k: e[k] for k in safe_keys if k in e} for e in scoped][-30:]
            if not clean:
                return gr.update(), latest
            data = html.escape(json.dumps(clean, ensure_ascii=True), quote=True)
            return '<span data-ff-events="' + data + '"></span>', latest

        C['agent_ui_snapshot'].input(_ui_observation, inputs=[C['agent_ui_snapshot'], state, C['asset_gallery']],
                                     outputs=[], show_progress='hidden', queue=False, api_name=False)
        C['agent_ui_timer'].tick(_ui_agent_events, inputs=[state, C['agent_ui_cursor']],
                                 outputs=[C['agent_ui_events'], C['agent_ui_cursor']],
                                 show_progress='hidden', queue=False, api_name=False)
        history_dd = C["history_dd"]
        history_delete = C["history_delete"]
        btn_new_top = C["btn_new_top"]
        asset_side = C["asset_side"]
        asset_pick = C["asset_pick"]
        asset_preview = C["asset_preview"]
        asset_model_preview = C["asset_model_preview"]
        asset_refresh = C["asset_refresh"]
        asset_open = C["asset_open"]
        asset_path = C["asset_path"]
        asset_copy_file = C["asset_copy_file"]
        asset_del = C["asset_del"]
        asset_ref = C["asset_ref"]
        asset_rev = C["asset_rev"]
        asset_revision_prompt = C["asset_revision_prompt"]
        asset_msg = C["asset_msg"]
        asset_confirm = C["asset_confirm"]
        setup_bar = C["setup_bar"]
        hero = C["hero"]
        chatbot = C["chatbot"]
        msg = C["msg"]
        send = C["send"]
        ref_up = C["ref_up"]
        btn_model = C["btn_model"]
        edit_prompt = C["edit_prompt"]
        btn_edit_submit = C["btn_edit_submit"]
        # 2026-12-18：图片工坊（抠图/换背景/局部重绘·消除）
        ws_mode = C["ws_mode"]
        ws_editor = C["ws_editor"]
        ws_prompt = C["ws_prompt"]
        ws_bg_color = C["ws_bg_color"]
        ws_bg_img = C["ws_bg_img"]
        ws_run = C["ws_run"]
        ws_out = C["ws_out"]
        ws_file = C["ws_file"]
        ws_status = C["ws_status"]
        # 2026-12-18：模板 / 一键同款（P0-3）
        tpl_pick = C["tpl_pick"]
        tpl_desc = C["tpl_desc"]
        tpl_img = C["tpl_img"]
        tpl_prompt = C["tpl_prompt"]
        tpl_params = C["tpl_params"]
        tpl_run = C["tpl_run"]
        tpl_status = C["tpl_status"]
        # 2026-12-18：改模 · 版本（P0-6）
        me_op = C["me_op"]
        me_param = C["me_param"]
        me_tex = C["me_tex"]
        me_run = C["me_run"]
        me_refresh = C["me_refresh"]
        me_version = C["me_version"]
        me_rollback = C["me_rollback"]
        me_undo = C["me_undo"]
        me_status = C["me_status"]
        me_cmp = C["me_cmp"]
        me_compare = C["me_compare"]
        me_cmp_a = C["me_cmp_a"]
        me_cmp_b = C["me_cmp_b"]
        me_cmp_txt = C["me_cmp_txt"]
        btn_refine = C["btn_refine"]
        btn_gen = C["btn_gen"]
        btn_image_only = C["btn_image_only"]
        gallery_panel = C["gallery_panel"]
        agent_mode_panel = C["agent_mode_panel"]
        local_tools_out = C["local_tools_out"]
        btn_edit = C["btn_edit"]
        btn_new = C["btn_new"]
        btn_stl = C["btn_stl"]
        btn_adopt = C["btn_adopt"]
        viewer = C["viewer"]
        quality_radio = C["quality_radio"]
        btn_calib = C["btn_calib"]
        img_model_dd = C["img_model_dd"]
        model_3d_dd = C["model_3d_dd"]
        progress = C["progress"]
        stl_file = C["stl_file"]
        # 2026-12-08：候选图选择器 + 张数滑块（独立组件，不进 ui_outputs）
        cand_gallery = C["cand_gallery"]
        cand_hint = C["cand_hint"]
        cand_count = C["cand_count"]
        auto_timer = C["auto_timer"]
        sidebar = C["sidebar"]
        model_mgmt_html = C["model_mgmt_html"]
        model_mgmt_dd = C["model_mgmt_dd"]
        model_mgmt_use = C["model_mgmt_use"]
        model_mgmt_dl = C["model_mgmt_dl"]
        model_mgmt_del = C["model_mgmt_del"]
        model_mgmt_msg = C["model_mgmt_msg"]
        model_confirm = C["model_confirm"]

        # ── 事件绑定 ──────────────────────────────────────
        # 12 个：chat, hero, viewer, 6 按钮, sidebar, history, **进度环**
        # （改这里必须同步 _update_ui 的返回值元数）
        # 14 个：chat, hero, viewer, 7 按钮, sidebar, history, 进度环, STL 文件卡片
        # 「🎯 采用」是 selecting 阶段新加的（联网找图后用户必须确认 → 端到端 bug A 修）
        ui_outputs = [chatbot, hero, viewer, btn_refine, btn_gen, btn_edit, btn_model, btn_new,
                      btn_stl, btn_adopt, sidebar, history_dd, progress, stl_file]

        # ★★ 2026-12-08：候选图选择器 + 张数 ★★
        # 这两个是**独立组件**，不进 ui_outputs（那 14 个的元数是守卫钉死的，
        # 加进去会让所有 handler 的 yield 形状漂移 → 串位置）。它们各自用自己的事件。
        def _gallery_updates(st: dict, note: str = ""):
            """按 state 算候选图区的 (值, 可见性, 提示文案)。"""
            cands = [c for c in ((st or {}).get("candidates") or []) if c and Path(c).is_file()]
            if len(cands) <= 1:
                return gr.update(visible=False, value=[]), ""
            sel = (st or {}).get("selected") or ""
            sel_no = ""
            for i, c in enumerate(cands):
                if str(c) == str(sel):
                    sel_no = str(i + 1)
                    break
            if sel_no:
                tip = f"已选第 **{sel_no}** 张。"
                if st.get("stl_path") and Path(st["stl_path"]).is_file():
                    tip += " 已导出 STL，可在下方预览模型或下载文件。"
                elif st.get("glb_path") and Path(st["glb_path"]).is_file():
                    tip += " 模型已生成，可在下方预览或导出 STL。"
                else:
                    tip += " 点击「生成 3D」开始建模。"
            else:
                tip = (f"👆 共 **{len(cands)}** 张候选，**点一张选中它**，"
                       "选中后才能「生成 3D」。")
            gal = [(c, f"图 {i+1}") for i, c in enumerate(cands)]
            return gr.update(value=gal, visible=True), tip

        def on_candidate_count(n, current):
            st = dict(current or {})
            st["preview_candidates"] = conv._candidate_count({"preview_candidates": n})
            if st.get("path"):
                pm.save_project(st)
            return st

        def on_pick_candidate(current, evt: gr.SelectData):
            st = current or {}
            shown = [c for c in st.get("candidates", []) if c and Path(c).is_file()]
            index = evt.index[0] if isinstance(evt.index, (list, tuple)) else evt.index
            if not isinstance(index, int) or not 0 <= index < len(shown):
                return st, *_gallery_updates(st), *_update_ui_with_note(st, "候选图已变化，请重新选择。")
            try:
                # Keep original indexes when a candidate file has disappeared.
                selected = shown[index]
                result = ConversationManager(project=st)._do_select_image(st, st["candidates"].index(selected))
                st = result["project"]
                pm.save_project(st)
            except (OSError, ValueError) as exc:
                return st, *_gallery_updates(st), *_update_ui_with_note(st, f"未能选择图片：{exc}")
            return st, *_gallery_updates(st), *_update_ui(st)

        def _restore_controls(st):
            st = st or {}
            return (conv._candidate_count(st), *_gallery_updates(st), arm_heartbeat(st),
                    st.get("quality") or "高质量", st.get("image_model") or img_model_dd.value or None,
                    st.get("model_3d") or model_3d_dd.value or None)

        restore_outputs = [cand_count, cand_gallery, cand_hint, auto_timer, quality_radio, img_model_dd, model_3d_dd]
        def _open_workspace(st):
            # Gradio freezes initial state at build time. Reload a saved project on page refresh.
            folder = (st or {}).get("folder")
            if folder and (pm.PROJECTS_DIR / folder / "meta.json").is_file():
                st = pm.load_project(folder)
                st["mode"] = "Agent"
            return st, *_update_ui(st), *_restore_controls(st)

        C["app_root"].load(_open_workspace, inputs=[state], outputs=[state, *ui_outputs, *restore_outputs],
                           show_progress="hidden", api_name=False)

        quality_radio.change(fn=on_quality_change, inputs=[quality_radio, state],
                         outputs=[state, sidebar], concurrency_id='ff_quality_change',
                         concurrency_limit=1)

        def _ui_quality_command(current, draft, gallery, request: gr.Request):
            from backend.agent_ui import ui_queue
            import html
            if not request or not request.session_hash or not (current or {}).get('folder') or draft:
                return (gr.update(),) * 22
            project = current['folder']
            command = ui_queue.claim(request.session_hash, project)
            if not command:
                return (gr.update(),) * 22
            try:
                if command['action'] == 'menu.open' and command['args'].get('region') == 'library':
                    data = html.escape(json.dumps({'id': command['id'], 'action': 'menu.open'},
                                                  ensure_ascii=True), quote=True)
                    return (gr.update(), gr.update(), gr.update(), gr.update(open=True),
                            '<span data-ff-command="' + data + '"></span>', *(gr.update(),) * 17)
                if command['action'] == 'chat.new':
                    from backend.agent_ui.dispatch import ui_snapshot
                    snapshot = ui_snapshot(request.session_hash, project)
                    if (snapshot.get('age_s') is None or snapshot['age_s'] > 5
                            or 'new_project_top' not in snapshot.get('elem_ids', [])):
                        raise ValueError('新建对话按钮当前不可见')
                    if current.get('phase') == 'generating':
                        raise ValueError('当前任务正在生成，请稍后新建对话')
                    result = next(on_btn_new(dict(current)))
                    new_state, ui = result[0], result[1:]
                    new_project = new_state.get('folder')
                    if not new_project or new_project == project:
                        raise ValueError('未创建新的对话')
                    if not ui_queue.bind_result_project(command['id'], request.session_hash, project, new_project):
                        raise ValueError('新对话命令已失效，无法确认界面')
                    history_update = ui[11]
                    labels = dict((value, label) for label, value in history_update.get('choices', []))
                    data = html.escape(json.dumps({'id': command['id'], 'action': 'chat.new',
                                                  'project': new_project, 'label': labels.get(new_project, '')},
                                                 ensure_ascii=True), quote=True)
                    return (new_state, ui[10], gr.update(), gr.update(),
                            '<span data-ff-command="' + data + '"></span>', *(gr.update(),) * 4,
                            *ui[:10], *ui[11:])
                if command['action'] == 'library.select':
                    from backend.agent_ui.visible_assets import visible_assets, resolve_visible_asset
                    indices = [x['index'] for x in visible_assets(request.session_hash, project)]
                    asset = resolve_visible_asset(request.session_hash, project, command['args']['option_id'],
                                                  _gallery_entries(gallery, indices))
                    if not asset:
                        raise ValueError('作品列表已变化或当前不可见')
                    selected = _choose_picture_index(asset['index'], expected_path=asset['path'])
                    data = html.escape(json.dumps({'id': command['id'], 'action': 'library.select',
                                                   'index': asset['index']}, ensure_ascii=True), quote=True)
                    return (gr.update(), gr.update(), gr.update(), gr.update(),
                            '<span data-ff-command="' + data + '"></span>', *selected, *(gr.update(),) * 13)
                if current.get('quality') != command.get('expected_quality'):
                    ui_queue.complete(command['id'], request.session_hash, project,
                                      success=False, detail='用户已更改质量')
                    return (gr.update(),) * 22
                quality = command['args']['quality']
                updated, side = on_quality_change(quality, current)
                data = html.escape(json.dumps({'id': command['id'], 'quality': quality},
                                              ensure_ascii=True), quote=True)
                return updated, side, quality, gr.update(), '<span data-ff-command="' + data + '"></span>', *(gr.update(),) * 17
            except Exception as exc:
                ui_queue.complete(command['id'], request.session_hash, project,
                                  success=False, detail=str(exc))
                return (gr.update(),) * 22

        C['agent_ui_timer'].tick(_ui_quality_command, inputs=[state, msg, C['asset_gallery']],
                                 outputs=[state, sidebar, quality_radio, C['asset_drawer'], C['agent_ui_command'],
                                          asset_pick, asset_preview, asset_model_preview, asset_msg] +
                                         [x for x in ui_outputs if x is not sidebar],
                                 show_progress='hidden', concurrency_id='ff_quality_change',
                                 concurrency_limit=1, api_name=False)

        btn_calib.click(fn=on_calibrate, inputs=[state],
                        outputs=[sidebar, C["calib_result"]], show_progress="minimal", trigger_mode="once")

        img_model_dd.change(fn=on_model_change, inputs=[img_model_dd, model_3d_dd, state],
                        outputs=[state, sidebar])
        model_3d_dd.change(fn=on_model_change, inputs=[img_model_dd, model_3d_dd, state],
                       outputs=[state, sidebar])

        def _asset_refresh():
            from backend import gallery as _gallery
            return asset_ui.sidebar_html(), gr.update(choices=asset_ui.choices()), _gallery.gallery_html()

        def _sync_model_choices(current):
            current = current or {}
            return (gr.update(value=current["image_model"]) if current.get("image_model") else gr.update(),
                    gr.update(value=current["model_3d"]) if current.get("model_3d") else gr.update())

        send.click(fn=on_submit, inputs=[msg, state], outputs=[msg, state] + ui_outputs).then(
                    fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
                    _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel]).then(
                    _sync_model_choices, inputs=[state], outputs=[img_model_dd, model_3d_dd]).then(
            _gallery_updates, inputs=[state], outputs=[cand_gallery, cand_hint], show_progress="hidden")
        btn_work = C["btn_work"]
        btn_work.click(fn=on_submit, inputs=[msg, state], outputs=[msg, state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel]).then(
            _sync_model_choices, inputs=[state], outputs=[img_model_dd, model_3d_dd]).then(
            _gallery_updates, inputs=[state], outputs=[cand_gallery, cand_hint], show_progress="hidden")
        msg.submit(fn=on_submit, inputs=[msg, state], outputs=[msg, state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel]).then(
            _sync_model_choices, inputs=[state], outputs=[img_model_dd, model_3d_dd]).then(
            _gallery_updates, inputs=[state], outputs=[cand_gallery, cand_hint], show_progress="hidden")

        def _quick_action(text, current):
            if not cap_router.route(text, current or {}):
                yield gr.skip(), current, *_update_ui_with_note(current or {}, "请先生成或引用一个 3D 模型，再开始处理。")
                return
            for row in on_submit(text, current):
                yield gr.skip(), *row[1:]

        C["quick_run"].click(fn=_quick_action, inputs=[C["quick_action"], state],
                             outputs=[msg, state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])

        # 上传参考图：直接进"已选图"状态（phase=selecting）→ 点生成建模就按它建模
        ref_up.upload(fn=on_reference_uploaded, inputs=[ref_up, state],
                      outputs=[state] + ui_outputs)

        # 上传图片 + 提示词 → 改图；不自动建模
        btn_edit_submit.click(fn=on_upload_and_edit, inputs=[ref_up, edit_prompt, state],
                              outputs=[state] + ui_outputs).then(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])

        # 2026-12-18：图片工坊 —— 抠图/换背景/局部重绘·消除，输出回写当前组参考图（可直接点生成 3D）
        ws_run.click(
            fn=on_image_workshop,
            inputs=[ws_mode, ws_editor, ws_prompt, ws_bg_color, ws_bg_img, state],
            outputs=[state] + ui_outputs + [ws_out, ws_file, ws_status],
            concurrency_limit=1,
        ).then(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])

        # 2026-12-18：模板 / 一键同款（P0-3；结果进当前作品候选/对话/资产）
        tpl_pick.change(fn=on_template_pick, inputs=[tpl_pick],
                        outputs=[tpl_prompt, tpl_desc, tpl_params])
        tpl_run.click(
            fn=on_template_run,
            inputs=[tpl_pick, tpl_img, tpl_prompt, state, tpl_params],
            outputs=[state] + ui_outputs + [tpl_status],
            concurrency_limit=1,
        ).then(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])

        # 2026-12-18：改模 · 版本（P0-6；每次改模存一版，可回退）
        me_refresh.click(fn=on_model_edit_refresh, inputs=[state], outputs=[me_version, me_cmp, me_status])
        me_run.click(
            fn=on_model_edit_apply,
            inputs=[me_op, me_param, me_tex, state],
            outputs=[state] + ui_outputs + [me_version, me_cmp, me_status],
            concurrency_limit=1,
        ).then(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])
        me_rollback.click(
            fn=on_model_edit_rollback,
            inputs=[me_version, state],
            outputs=[state] + ui_outputs + [me_version, me_cmp, me_status],
            concurrency_limit=1,
        ).then(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])
        me_undo.click(
            fn=on_model_edit_undo,
            inputs=[state],
            outputs=[state] + ui_outputs + [me_version, me_cmp, me_status],
            concurrency_limit=1,
        ).then(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])
        me_compare.click(fn=on_model_edit_compare, inputs=[me_cmp, state],
                         outputs=[me_cmp_a, me_cmp_b, me_cmp_txt])

        # 2026-09-25：去掉了「🌐 联网找」入口（界面精简）——
        # 想联网找就点 🖼 上传按钮旁边的"联网找"提示（todo）。

        # 联网找图后让用户确认"是不是想要这张" → 才标为 ref_upload
        btn_adopt.click(fn=on_adopt_as_reference, inputs=[state],
                        outputs=[state] + ui_outputs)

        # 「自动继续」心跳接线：outputs = state + 11 个 UI + timer（timer 让心跳能关自己）。
        # 布防方（on_submit / on_btn_generate）负责把它打开，所以那两个事件也要带 timer 输出。
        auto_timer.tick(fn=on_autopilot_tick, inputs=[state], outputs=[state] + ui_outputs + [auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])

        # 用户一开始打字就取消「自动继续」（"5 秒内没有输入修改需求"里的"输入"）
        # trigger_mode="always_last"：打字停下后才发一次（每次按键都发会让界面一直闪 ✗）
        msg.input(fn=on_typing, inputs=[state], outputs=[state, auto_timer],
                  trigger_mode="always_last")

        btn_refine.click(fn=on_btn_refine, inputs=[state], outputs=[state] + ui_outputs)
        # generator 事件：outputs 需含 state + 所有 UI

        for _cmd, _btn in (("status", C["ff_status_btn"]),
                           ("doctor", C["ff_doctor_btn"]),
                           ("update", C["ff_update_btn"]),
                           ("verify", C["ff_verify_btn"])):
            _btn.click(fn=lambda c=_cmd: on_forgeform_tool(c), outputs=[local_tools_out],
                       concurrency_limit=1)
        C["local_status_btn"].click(fn=on_local_tools_status,
                                    outputs=[local_tools_out], concurrency_limit=1)
        C["local_shell"].change(fn=on_local_shell, inputs=[C["local_shell"]],
                                outputs=[local_tools_out])

        btn_gen.click(fn=on_generate_draft, inputs=[msg, state], outputs=[msg, state] + ui_outputs,
                       concurrency_id="ff_image_draft", concurrency_limit=1).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel]).then(
            # 出图后刷新候选图选择区（2026-12-08：多图要让人挑）
            fn=_gallery_updates, inputs=[state], outputs=[cand_gallery, cand_hint])

        # 只出图：不布防自动建模，用户满意后再手动点「生成 3D」
        btn_image_only.click(fn=on_image_only_draft, inputs=[msg, state], outputs=[msg, state] + ui_outputs,
                       concurrency_id="ff_image_draft", concurrency_limit=1).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel]).then(
            fn=_gallery_updates, inputs=[state], outputs=[cand_gallery, cand_hint])

        # 出图张数：改了就写进本组 state，下一次出图生效（不触发重新生成）
        cand_count.input(fn=on_candidate_count, inputs=[cand_count, state], outputs=[state],
                          concurrency_id='ff_quality_change', concurrency_limit=1)
        # 点缩略图 → 选中该张（选中后「生成 3D」才放行）
        cand_gallery.select(fn=on_pick_candidate, inputs=[state],
                            outputs=[state, cand_gallery, cand_hint] + ui_outputs, trigger_mode="always_last")
        btn_edit.click(fn=on_btn_edit, inputs=[state], outputs=[state] + ui_outputs)
        btn_model.click(fn=on_btn_model, inputs=[state], outputs=[state] + ui_outputs).then(
            fn=arm_heartbeat, inputs=[state], outputs=[auto_timer]).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])
        btn_stl.click(fn=on_btn_export_stl, inputs=[state], outputs=[state] + ui_outputs).then(
            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])
        btn_new.click(fn=on_btn_new, inputs=[state], outputs=[state] + ui_outputs).then(
            _restore_controls, inputs=[state], outputs=restore_outputs)
        btn_new_top.click(fn=on_btn_new, inputs=[state], outputs=[state] + ui_outputs,
                          concurrency_id='ff_quality_change', concurrency_limit=1).then(
            _restore_controls, inputs=[state], outputs=restore_outputs)

        # ── 产物库：刷新 / 打开 ─────────────────────────────
        def _asset_open(path):
            if not path or not Path(path).is_file():
                return gr.update(value=None, visible=False), gr.update(value=None, visible=False), "请选择存在的产物。"
            suffix = Path(path).suffix.lower()
            if suffix in (".png", ".jpg", ".jpeg", ".webp"):
                return gr.update(value=path, visible=True), gr.update(value=None, visible=False), "图片已打开。"
            if suffix in (".glb", ".gltf", ".obj", ".stl"):
                return gr.update(value=None, visible=False), gr.update(value=path, visible=True), "模型已打开。"
            return gr.update(value=None, visible=False), gr.update(value=None, visible=False), "当前格式暂不支持预览。"

        def _library_page(page, delta=0):
            images, models = asset_ui.visual_assets()
            page = max(0, min(int(page or 0) + delta, max(0, (len(models) - 1) // 4)))
            previews, buttons = [], []
            for index in range(4):
                pos = page * 4 + index
                path, label = models[pos] if pos < len(models) else (None, "模型")
                previews.append(gr.update(value=path, label=label, visible=bool(path)))
                buttons.append(gr.update(visible=bool(path)))
            return (gr.update(value=images), [p for p, _ in models], page,
                    f"第 {page + 1} 页 · 共 {len(models)} 件模型", *previews, *buttons)

        library_outputs = [C["asset_gallery"], C["model_paths"], C["model_page"], C["model_page_info"]] + C["model_previews"] + C["model_selects"]
        C["model_prev"].click(lambda p: _library_page(p, -1), inputs=[C["model_page"]], outputs=library_outputs)
        C["model_next"].click(lambda p: _library_page(p, 1), inputs=[C["model_page"]], outputs=library_outputs)
        def _choose_picture_index(index, expected_path=None):
            images, _ = asset_ui.visual_assets()
            path = images[index][0] if isinstance(index, int) and 0 <= index < len(images) else ""
            if expected_path is not None and (not path or Path(path).resolve() != Path(expected_path).resolve()):
                raise ValueError('作品已变化')
            return gr.update(value=path or None), *_asset_open(path)
        def _choose_picture(evt: gr.SelectData):
            index = evt.index[0] if isinstance(evt.index, (list, tuple)) else evt.index
            return _choose_picture_index(index)
        C["asset_gallery"].select(_choose_picture, outputs=[asset_pick, asset_preview, asset_model_preview, asset_msg],
                                  concurrency_id='ff_quality_change', concurrency_limit=1)
        def _choose_model(paths, page, index):
            pos = int(page or 0) * 4 + index
            path = paths[pos] if paths and 0 <= pos < len(paths) else ""
            return gr.update(value=path or None), *_asset_open(path)
        for i, button in enumerate(C["model_selects"]):
            button.click(lambda paths, page, i=i: _choose_model(paths, page, i),
                         inputs=[C["model_paths"], C["model_page"]],
                         outputs=[asset_pick, asset_preview, asset_model_preview, asset_msg])

        asset_refresh.click(_asset_refresh, outputs=[asset_side, asset_pick, gallery_panel],
                            api_name="asset_refresh", concurrency_id='ff_quality_change', concurrency_limit=1).then(
                                lambda page: _library_page(page, 0), inputs=[C["model_page"]], outputs=library_outputs,
                                concurrency_id='ff_quality_change', concurrency_limit=1)
        asset_open.click(_asset_open, inputs=[asset_pick], outputs=[asset_preview, asset_model_preview, asset_msg],
                         api_name="asset_open")
        asset_pick.change(lambda path: path or "", inputs=[asset_pick], outputs=[asset_path], api_name=False)
        asset_pick.change(_asset_open, inputs=[asset_pick],
                          outputs=[asset_preview, asset_model_preview, asset_msg], api_name=False)


        # Keep management events inside the Blocks context so controls really work.
        from backend import model_ui as _mu, asset_ops as _aops

        def _asset_id(path):
            if not path:
                return ""
            target = Path(path).resolve()
            for row in asset_store.list_assets(limit=None):
                if asset_store.absolute(row).resolve() == target:
                    return row["id"]
            return ""

        def _copy_asset(path):
            from backend.asset_clipboard import copy_registered_file
            try:
                return copy_registered_file(_asset_id(path))
            except Exception as exc:
                return f"复制失败：{exc}"

        asset_copy_file.click(_copy_asset, inputs=[asset_pick], outputs=[asset_msg], api_name=False)

        def _delete_asset(path, confirmed):
            if not confirmed:
                return "请先勾选确认，删除会移除文件。", gr.update(), gr.update(), False
            aid = _asset_id(path)
            ok, message = _aops.delete(aid) if aid else (False, "请先选择产物")
            return ("✓ " if ok else "✗ ") + message, asset_ui.sidebar_html(), gr.update(choices=asset_ui.choices(), value=None), False

        def _reference_asset(path, state):
            aid = _asset_id(path)
            ok, result = _aops.reference(aid) if aid else (False, "请先选择产物")
            if not ok:
                return state, "✗ " + result, *[gr.update() for _ in ui_outputs]
            if Path(result).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                try:
                    state = dict(state or {})
                    if not state.get("path"):
                        state = pm.create_project()
                    preview = _select_prepared_reference(state, result)
                    state["_asset_reference"] = True
                    conv._append_conversation(state, "assistant", "", "已引用图片。", images=[preview])
                    pm.save_project(state)
                    return state, "✓ 已作为参考图，可继续输入修改要求或生成 3D。", *_update_ui(state)
                except Exception as exc:
                    return state, f"✗ 参考图处理失败：{exc}", *[gr.update() for _ in ui_outputs]
            if Path(result).suffix.lower() != ".glb":
                return state, "当前对话只支持引用 GLB 模型；请先将该模型转换为 GLB。", *[gr.update() for _ in ui_outputs]
            state = dict(state or {})
            state.update(glb_path=result, phase="3d", stl_path="")
            pm.save_project(state)
            return state, "✓ 已作为当前模型，可继续导出 STL 或在对话中使用能力工作台。", *_update_ui(state)

        def _revise_asset(path, prompt, state):
            yield from on_asset_revise(_asset_id(path), prompt, state)

        def _ask_asset_delete(path):
            if not path:
                return gr.update(visible=False), "请先选择产物。"
            return gr.update(visible=True), ""
        asset_del.click(_ask_asset_delete, inputs=[asset_pick], outputs=[C["asset_delete_panel"], asset_msg])
        C["asset_delete_no"].click(lambda: gr.update(visible=False), outputs=[C["asset_delete_panel"]])
        confirmed_asset = gr.State(True)
        C["asset_delete_yes"].click(_delete_asset, inputs=[asset_pick, confirmed_asset],
                        outputs=[asset_msg, asset_side, asset_pick, asset_confirm],
                        concurrency_id='ff_quality_change', concurrency_limit=1).then(
                            lambda page: _library_page(page, 0), inputs=[C["model_page"]], outputs=library_outputs,
                            concurrency_id='ff_quality_change', concurrency_limit=1).then(
                            lambda: gr.update(visible=False), outputs=[C["asset_delete_panel"]])
        asset_ref.click(_reference_asset, inputs=[asset_pick, state],
                        outputs=[state, asset_msg] + ui_outputs)
        asset_rev.click(_revise_asset, inputs=[asset_pick, asset_revision_prompt, state],
                        outputs=[state, asset_msg] + ui_outputs).then(
                            _asset_refresh, outputs=[asset_side, asset_pick, gallery_panel])

        model_mgmt_dd.change(_mu.panel_html, inputs=[model_mgmt_dd], outputs=[model_mgmt_html])
        def _model_action(choice, action, confirmed=False):
            if action == "delete" and not confirmed:
                return "请先勾选确认，删除会移除模型文件。", _mu.panel_html(choice), gr.update(), False
            fn = {"use": _mu.do_switch, "download": _mu.do_download, "delete": _mu.do_delete}[action]
            result = fn(choice)
            return result, _mu.panel_html(choice), gr.update(choices=_mu.choices()), False
        for button, action in ((model_mgmt_use, "use"), (model_mgmt_dl, "download"), (model_mgmt_del, "delete")):
            button.click(lambda choice, confirmed, action=action: _model_action(choice, action, confirmed),
                         inputs=[model_mgmt_dd, model_confirm],
                         outputs=[model_mgmt_msg, model_mgmt_html, model_mgmt_dd, model_confirm])


        delete_panel = C["delete_conversation_panel"]
        delete_target = gr.State("")

        def _ask_delete(folder, current):
            target = folder or (current or {}).get("folder") or ""
            if not target:
                gr.Warning("请先选择要删除的对话。")
                return "", gr.update(visible=False)
            return target, gr.update(visible=True)

        def _delete_conversation(folder, current):
            if not folder:
                return current, *[gr.update() for _ in ui_outputs], gr.update(), gr.update(visible=False)
            try:
                pm.delete_project(folder, confirmed=True)
                if (current or {}).get("folder") == folder:
                    # Avoid saving deleted state through ConversationManager.new_project.
                    current = pm.create_project()
                return current, *_update_ui(current), gr.Timer(active=False), gr.update(visible=False)
            except Exception as exc:
                gr.Warning(f"删除对话失败：{exc}")
                return current, *[gr.update() for _ in ui_outputs], gr.update(), gr.update(visible=False)

        history_delete.click(_ask_delete, inputs=[history_dd, state], outputs=[delete_target, delete_panel])
        C["delete_conversation_no"].click(lambda: ("", gr.update(visible=False)),
                                           outputs=[delete_target, delete_panel])
        C["delete_conversation_yes"].click(_delete_conversation, inputs=[delete_target, state],
                                            outputs=[state] + ui_outputs + [auto_timer, delete_panel],
                                            concurrency_id='ff_quality_change', concurrency_limit=1)

        history_dd.input(fn=on_switch_project, inputs=[history_dd], outputs=[state],
                         concurrency_id='ff_quality_change', concurrency_limit=1).then(
            fn=_update_ui, inputs=[state], outputs=ui_outputs).then(
            _restore_controls, inputs=[state], outputs=restore_outputs)


    app, _C = build_layout(initial, hist_choices, _init_btns,
                           _init_glb if _init_glb_ok else None, _init_glb_ok,
                           _init_stl_ok, _init_stl, conv, CSS, THEME, THEME_JS, wire=_wire)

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
        try:
            return mm.download_model(kind, key)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))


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
            # 2026-12-06 修（P1）：这个作用域里没有 state，原来是 NameError 被吞掉，
            # 于是 logs/metrics-*.jsonl 的"当时在干什么"一栏永远是空。
            # 改用进程级的当前项目（conv.current_project）。
            try:
                proj = getattr(conv, "current_project", None) or {}
                return str(proj.get("phase", "") or "")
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
        if os.environ.get("FOUNDRY_PORT_STRICT") == "1" and (_r["action"] != "use" or _r["port"] != _want):
            print(f"[port] {_want} 已被占用，通知启动器重新选择端口", flush=True)
            raise SystemExit(1)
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


    from starlette.middleware import Middleware as _Middleware
    app.launch(
        server_name=os.environ.get("FOUNDRY_HOST", "127.0.0.1"),
        server_port=_port,
        share=False,
        # 2026-12-05：浏览器标签页也用铸想的图标
        favicon_path=str(ROOT / "docs" / "assets" / "icon.png"),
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
    from backend.agent_ui import auth as _agent_auth


    # 2026-11-30：/healthz —— 部署体检接口（和 __forgeform_id 用同一个 server_app）
    try:
        from backend import health as _health
        _health.register(_sa)
        print('[health] /healthz 已注册', flush=True)
    except Exception as _e:
        print(f'[health] /healthz 注册失败: {_e!r}', flush=True)
    # ★ 2026-11-17 身份：launch() 之后 add_middleware 不生效（FastAPI 已启动），
    #   所以用一个**自定义路由**暴露"我是哪份安装"。ports.who_is 会先探这个。
    try:
        from backend.ports import ROOT_TAG
        _ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

        @_sa.get("/__forgeform_id")
        def _forgeform_id():
            return {"root": ROOT_TAG, "kind": "app", "version": _ver, "workspace_ui": "forge-local-1"}
    except Exception as _e:
        print(f"[port] 身份路由没加上（不影响使用）: {_e}", flush=True)
    from backend.viewer_compat import register_viewer_compat
    register_viewer_compat(_sa)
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
    #   用户要求："帮他们没做完的做完，做完的检查质量不好的重做"。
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

    # ── Agent 通道（2026-12-05 M1）────────────────────────────────
    # 与 UI 同一份注册表、同一个 dispatch：Agent 能做的 = 用户能点的。
    from fastapi import Request
    from backend import agent_ui as _agui
    from backend.agent_ui import auth as _agent_auth



    def _agent_ctx():
        return conv, (conv.current_project or {})

    _agui.register_context(_agent_ctx)
    _agui.instance.publish_state()

    @_sa.get("/agent/state")
    def _agent_state(request: Request, session_id: str = '', project_id: str = ''):
        _agent_auth.require(request)
        try:
            return _JSON(_agui.state_snapshot(session_id=session_id, project_id=project_id))
        except PermissionError as exc:
            return _JSON({'ok': False, 'error': str(exc)}, status_code=403)

    @_sa.post("/agent/act")
    def _agent_act(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        return _JSON({'ok': False, 'error': '请使用同会话的 /agent/choose'}, status_code=403)

    @_sa.post("/agent/menu")
    def _agent_menu(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        return _JSON({'ok': False, 'error': '菜单展开暂不支持远程操作'}, status_code=403)

    @_sa.get("/agent/actions")
    def _agent_actions(request: Request):
        _agent_auth.require(request)
        acts = _agui.public_actions()
        return _JSON({"actions": [{"id": a.id, "region": a.region, "label": a.label,
                                   "requires_open": list(a.requires_open),
                                   "args": [{"name": s.name, "type": s.type,
                                             "required": s.required,
                                             "choices": list(s.choices)} for s in a.args]}
                                  for a in acts.values()]})

    @_sa.post("/agent/tutorial")
    def _agent_tutorial(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        return _JSON({'ok': False, 'error': '教程操作尚未接入同会话界面'}, status_code=403)

    @_sa.get("/agent/choices")
    def _agent_choices(request: Request, session_id: str = '', project_id: str = ''):
        _agent_auth.require(request)
        try:
            return _JSON(_agui.choices(session_id=session_id, project_id=project_id))
        except PermissionError as exc:
            return _JSON({'ok': False, 'error': str(exc)}, status_code=403)

    @_sa.post("/agent/choose")
    def _agent_choose(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        payload = payload or {}
        try:
            actor = str(_agui.instance.owner().get("agent_id") or "")
            if not actor or actor.casefold() in ('human', 'tutorial'):
                raise PermissionError('请先以 Agent 身份取得实例使用权')
            return _JSON({"ok": True, **_agui.choose(str(payload.get("choice") or ""),
                                                     payload.get("payload") or {}, actor=actor,
                                                     session_id=str(payload.get('session_id') or ''),
                                                     project_id=str(payload.get('project_id') or ''))})
        except PermissionError as exc:
            return _JSON({"ok": False, "error": str(exc)}, status_code=403)
        except ValueError as exc:
            return _JSON({"ok": False, "error": str(exc)}, status_code=422)

    @_sa.post("/agent/ui-snapshot")
    def _agent_ui_snapshot(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        """浏览器上报：屏幕上真正看得到哪些 elem_id。

        之后 Agent 能调哪些按钮，以这份快照为准（而不是让 Agent 自己猜 phase）。
        """
        # 屏幕快照只能由同会话回调写入（session_id + project_id），
        # HTTP 直接上报会被伪造，一律拒绝。
        return _JSON({'ok': False, 'error': '界面状态仅通过同会话回调上报'}, status_code=403)

    @_sa.post("/agent/claim")
    def _agent_claim(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        """一个铸想实例同一时刻只归一个本地 Agent。"""
        payload = payload or {}
        try:
            if str(payload.get('agent_id') or '').strip().casefold() in ('human', 'tutorial'):
                raise ValueError('保留身份不可用于 Agent')
            return _JSON({"ok": True, "owner": _agui.instance.claim(
                str(payload.get("agent_id") or ""), str(payload.get("note") or ""))})
        except PermissionError as exc:
            return _JSON({"ok": False, "error": str(exc)}, status_code=409)
        except ValueError as exc:
            return _JSON({"ok": False, "error": str(exc)}, status_code=422)

    @_sa.get('/agent/commands/{command_id}')
    def _agent_command_status(command_id: str, request: Request):
        _agent_auth.require(request)
        from backend.agent_ui import ui_queue
        command = ui_queue.status(command_id)
        if command is None:
            return _JSON({'ok': False, 'error': '命令不存在'}, status_code=404)
        return _JSON({'ok': True, 'command': command})

    @_sa.get('/agent/sessions')
    def _agent_sessions(request: Request):
        _agent_auth.require(request)
        from backend.agent_ui.dispatch import active_ui_sessions
        return _JSON({'ok': True, 'sessions': active_ui_sessions()})

    @_sa.post("/agent/release")
    def _agent_release(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        payload = payload or {}
        try:
            return _JSON({"ok": True, "owner": _agui.instance.release(str(payload.get("agent_id") or ""))})
        except PermissionError as exc:
            return _JSON({"ok": False, "error": str(exc)}, status_code=409)

    @_sa.get("/agent/instances")
    def _agent_instances(request: Request):
        _agent_auth.require(request)
        """本机所有铸想实例（Agent 用它挑“用哪个铸想”）。"""
        return _JSON({"instances": _agui.instance.discover()})

    @_sa.get("/agent/activity")
    def _agent_activity(request: Request, limit: int = 20, actor: str = ""):
        _agent_auth.require(request)
        """最近的操作流水（人 + Agent 同一条流）。"""
        from pathlib import Path as _P
        p = _P("logs") / "agent-ops.jsonl"
        if not p.is_file():
            return _JSON({"items": []})
        lines = p.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        items = []
        for line in lines[-max(1, min(int(limit), 200)):]:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if actor and e.get("actor") != actor:
                continue
            items.append(e)
        return _JSON({"items": items[::-1]})

    @_sa.get("/agent/tutorials")
    def _agent_tutorials(request: Request):
        _agent_auth.require(request)
        from pathlib import Path as _P
        base = _P("agent") / "tutorials"
        items = []
        if base.is_dir():
            for f in sorted(base.glob("*.md")):
                items.append({"action": f.stem.replace("-", "."), "path": str(f)})
        return _JSON({"tutorials": items})

    @_sa.get("/agent/events")
    def _agent_events(request: Request, seq: int = 0, wait: float = 20):
        _agent_auth.require(request)
        """长轮询（CF 隧道 100s 上限内）：返回 seq 之后的新事件。"""
        from backend.agent_ui import events as _ev
        evts = _ev.wait_for(int(seq), timeout=min(max(float(wait), 0.0), 25.0))
        return _JSON({"events": evts, "seq": evts[-1]["seq"] if evts else int(seq)})

    @_sa.post("/agent/focus")
    def _agent_focus(request: Request, payload: dict | None = None):
        _agent_auth.require(request)
        payload = payload or {}
        return _JSON(_agui.set_focus(str(payload.get("region") or ""),
                                     str(payload.get("action") or ""),
                                     str(payload.get("item") or "")))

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

# -*- coding: utf-8 -*-
"""界面布局（从 app.py 的 build() 搬出，2026-11-29）。

只负责「摆件」：返回 Gradio Blocks 和组件字典；不绑定任何事件。
接线在 app.py 里做 —— 这样改版式不会碰到业务，改业务不会碰到版式。
"""
from __future__ import annotations

import json
from pathlib import Path

import gradio as gr

from backend import asset_ui, model_ui, setup_hint, gallery
from backend import capability_ui

from .pure import _buttons_for_phase, _chat_value, ring_html
from .sidebar import build_sidebar

ROOT = Path(__file__).resolve().parent.parent


def build_layout(initial: dict, hist_choices: list, init_btns: dict,
                 init_glb, init_glb_ok: bool, init_stl_ok: bool, init_stl, conv, css: str,
                 theme, js: str, wire=None):
    """摆好所有组件，返回 (blocks, {名字: 组件})。"""

    # Babylon in Gradio 5 picks WebGPU by property presence, even on systems
    # where Chromium exposes the API but has no adapter. Limit fallback to this page.
    viewer_head = """<script>
    (async () => {
      if (!navigator.gpu || !("chrome" in window)) return;
      try { if (await navigator.gpu.requestAdapter()) return; } catch (_) {}
      const proto = Object.getPrototypeOf(navigator);
      if (Object.getOwnPropertyDescriptor(proto, "gpu")?.configurable) {
        Reflect.deleteProperty(proto, "gpu");
      }
    })();
    </script>"""
    from ui.brand import brand_head
    with gr.Blocks(title="铸想 ForgeForm", css=css, head=viewer_head + brand_head(), analytics_enabled=False,
                   theme=theme, js=js) as app:
        state = gr.State(initial)
        # Only DOM observations enter this channel; no Agent credential is sent to the page.
        agent_ui_snapshot = gr.Textbox(value="", elem_id="ff_ui_snapshot", show_label=False, container=False)
        agent_ui_events = gr.HTML("", elem_id="ff_ui_events")
        agent_ui_command = gr.HTML("", elem_id="ff_ui_command")
        agent_ui_cursor = gr.State(0)
        agent_ui_timer = gr.Timer(value=2, active=False)

        # ── 顶部导航条 ──────────────────────────────────
        with gr.Row(elem_classes="navbar"):
            gr.HTML(
                '<div class="nav-logo"><span class="nav-mark">铸</span><span>创作空间<small>FORGEFORM WORKSPACE</small></span></div>'
            )
            gr.HTML('<button type="button" id="ff_theme">日间</button>', elem_id="ff_theme_wrap")
            history_dd = gr.Dropdown(
                choices=hist_choices,
                value=initial.get("folder", ""),
                label="切换作品",
                elem_id="history_dd",
                show_label=False,
                scale=2,
                min_width=220,
            )
            btn_new_top = gr.Button("新建作品", variant="secondary", scale=1, min_width=96, elem_id="new_project_top")
            history_delete = gr.Button("删除对话", variant="secondary", scale=0, min_width=84, elem_id="history_delete")

        with gr.Group(visible=False, elem_id="delete_conversation_confirm") as delete_conversation_panel:
            gr.Markdown("确定删除这段对话吗？对话记录将被清除，生成的图片和模型会保留。")
            with gr.Row():
                delete_conversation_yes = gr.Button("确认删除", variant="stop", size="sm")
                delete_conversation_no = gr.Button("取消", variant="secondary", size="sm")

        gr.HTML('<nav class="workspace-jumps" aria-label="创作区快捷导航">'
                '<a href="#chatbox">对话</a><a href="#gallery_panel">产物</a>'
                '<a href="#workspace_details">项目设置</a><a href="?__view=assets" target="_blank" rel="noopener">作品库 ↗</a></nav>')

        # 实时硬件读数条：跑图/建模时能看见 GPU 利用率、显存、温度、功率、核心频率。
        # 独立 Timer 刷新，不参与对话那 11 个输出。
        from ui import hardware_panel as _hw
        try:
            from backend import monitor as _monitor
            _hw_init = _hw.render(_monitor.get_stats())
        except Exception:
            _hw_init = _hw.render(None)
        hw_panel = gr.HTML(_hw_init, elem_id="hw_panel")

        # ── 主体：左侧对话区（宽）+ 右侧侧边栏（窄）────
        with gr.Row(elem_classes="main-wrap"):
            # 左侧作品入口：展开后浏览和管理所有产物。
            with gr.Column(scale=2, min_width=236, elem_classes="asset-col"):
                with gr.Accordion("作品库", open=False, elem_id="asset_drawer") as asset_drawer:
                    gr.HTML('<div class="library-heading"><h2>你的作品</h2></div>')
                    _library_images, _library_models = asset_ui.visual_assets()
                    with gr.Tab("图片"):
                        asset_gallery = gr.Gallery(value=_library_images, label="图片作品", show_label=False, columns=4,
                                                   height=280, object_fit="cover", elem_id="asset_gallery")
                    with gr.Tab("3D 模型"):
                        model_page = gr.State(0)
                        model_paths = gr.State([p for p, _ in _library_models])
                        model_previews, model_selects = [], []
                        with gr.Row(elem_classes="library-model-grid"):
                            for _i in range(4):
                                _path, _label = _library_models[_i] if _i < len(_library_models) else (None, "")
                                with gr.Column():
                                    model_previews.append(gr.Model3D(value=_path, label=_label or "模型", height=220,
                                                                      clear_color=(0.30, 0.34, 0.36, 1.0),
                                                                      visible=bool(_path), interactive=False))
                                    model_selects.append(gr.Button("选择模型", visible=bool(_path), size="sm"))
                        with gr.Row():
                            model_prev = gr.Button("上一页", size="sm")
                            model_next = gr.Button("下一页", size="sm")
                            model_page_info = gr.Markdown(f"第 1 页 · 共 {len(_library_models)} 件模型")
                    asset_side = gr.HTML(asset_ui.sidebar_html(), elem_id="asset_side", visible=False)
                    asset_pick = gr.Dropdown(choices=asset_ui.choices(), value=None,
                                             label="选择产物", show_label=True,
                                             container=True, elem_id="asset_pick")
                    with gr.Row(elem_classes="asset-actions"):
                        asset_refresh = gr.Button("刷新", size="sm", elem_id="asset_refresh")
                        asset_open = gr.Button("打开选中", size="sm", variant="secondary",
                                               visible=True, elem_id="asset_open")
                    asset_preview = gr.Image(label="图片预览", visible=False, interactive=False,
                                             elem_id="asset_preview")
                    asset_model_preview = gr.Model3D(label="模型预览", visible=False, height=240,
                                                     elem_id="asset_model_preview")
                    with gr.Group(elem_classes="asset-tools"):
                        asset_path = gr.Textbox(label="产物路径", interactive=False, visible=True,
                                                elem_id="asset_path", value="")
                        asset_copy_file = gr.Button("复制文件 · Ctrl+Shift+C", size="sm", elem_id="asset_copy_file")
                        asset_copy = gr.Button("复制路径", size="sm", elem_id="asset_copy")
                        gr.HTML('<div id="asset_copy_status" role="status" aria-live="polite"></div>')
                        asset_revision_prompt = gr.Textbox(label="产物修改要求", placeholder="描述需要修改的内容",
                                                            lines=2, elem_id="asset_revision_prompt")
                        with gr.Row(elem_classes="asset-actions"):
                            asset_ref = gr.Button("用于对话", size="sm", variant="secondary", elem_id="asset_ref")
                            asset_rev = gr.Button("改一版", size="sm", variant="secondary", elem_id="asset_rev")
                        asset_confirm = gr.Checkbox(label="确认永久删除所选产物文件", value=False, visible=False)
                        asset_del = gr.Button("删除所选产物", size="sm", variant="stop", elem_id="asset_del")
                        with gr.Group(visible=False) as asset_delete_panel:
                            gr.Markdown("确定删除所选产物文件？此操作不可撤销。")
                            with gr.Row():
                                asset_delete_yes = gr.Button("确认删除", size="sm", variant="stop")
                                asset_delete_no = gr.Button("取消", size="sm")
                    asset_msg = gr.Markdown("", elem_id="asset_msg")
            with gr.Column(scale=7, min_width=300, elem_classes="chat-col"):
                # 首屏环境提示（缺模型/缺 ComfyUI 时把"该跑哪条命令"直接写在页面上）
                try:
                    from backend import setup_hint as _setup_hint
                    _hint = _setup_hint.banner_html()
                except Exception:
                    _hint = ""
                setup_bar = gr.HTML(_hint, elem_id="setup_hint", visible=bool(_hint))

                # 创作流程轨 + 进度条：放在创作区顶部，
                # 用户一眼看到"我在第几步 / 下一步该点什么"。
                try:
                    from ui import workflow_rail as _rail
                    _rail_init = _rail.render(dict(initial, glb_path=init_glb if init_glb_ok else "", stl_path=init_stl if init_stl_ok else ""))
                except Exception:
                    _rail_init = ring_html("")
                progress = gr.HTML(_rail_init, elem_id="progress_ring")

                hero = gr.HTML("", visible=False, elem_classes="hero-block")
                gr.HTML('''<details class="creation-starters" open aria-label="创作示例">
                  <summary class="starter-heading"><strong>从一个想法开始</strong><span>点选示例，修改后发送</span></summary>
                  <div class="starter-options">
                    <button type="button" data-ff-prompt="尺寸建模 收纳盒 100×70×35mm 壁厚 2mm"><span>01</span><b>做个收纳盒</b><small>尺寸建模 · 无需显卡</small></button>
                    <button type="button" data-ff-prompt="尺寸建模 圆筒 40×60mm 壁厚 2mm"><span>02</span><b>做个圆管</b><small>尺寸建模 · 两端贯通</small></button>
                    <button type="button" data-ff-prompt="生成一张陶瓷小狐狸摆件的设计图，圆润简洁，单个完整主体，白色背景"><span>03</span><b>设计一个摆件</b><small>生图 · 需要模型</small></button>
                    <button type="button" data-ff-prompt="帮我整理一份项目进度表格，包含任务、负责人、状态和截止日期"><span>04</span><b>整理项目进度</b><small>办公 · 本地助手</small></button>
                  </div><span id="starter-feedback" role="status" aria-live="polite"></span>
                </details>''', elem_id="creation_starters")
                gr.HTML('<div class="conversation-heading"><div><span class="live-dot"></span><strong>创作对话</strong></div><button id="chat_bottom_btn" type="button">↓ 回到底部</button></div>')
                chatbot = gr.Chatbot(
                    label="",
                    # 显式声明元组格式：不写的话 Gradio 每启动一次就警告一遍
                    # "type 参数没指定，默认按 tuples，将来会移除"。
                    # 这里的历史/增量都按 [[user, bot], ...] 处理，保持 tuples。
                    type="tuples",
                    allow_tags=False,   # 同上：Gradio 6 会改默认值，先钉住现在的行为
                    value=_chat_value(initial.get('conversation') or []) or [[None, conv.get_initial_message()]],
                    show_label=False,
                    elem_id="chatbox",
                    height=420,
                    # 对话不自动贴底；用聊天区下方的“回到底部”按钮。
                    autoscroll=False,
                )


                # Keep message entry directly beside the conversation, even with a 3D preview.
                with gr.Row(elem_classes="input-row input-row-chat"):
                    ref_up = gr.UploadButton("添加图片", file_types=["image"],
                                             size="sm", scale=0, min_width=88, elem_id="ref_up")
                    msg = gr.Textbox(placeholder="描述想法，或输入「尺寸建模 圆柱 40×60mm」", lines=1, max_lines=6,
                                     scale=8, min_width=120, elem_id="chat_input",
                                     show_label=False, container=False)
                    send = gr.Button("发送", variant="primary", scale=0, min_width=76, elem_id="send_btn")
                # ★ 2026-12-08：出图张数（1–9），用户要的。
                #   放在输入行下面、动作条上面 —— 它修饰的是"生成图片"这个动作。
                #   多张 = 让他从几张里挑，而不是一张定生死（6 GB 档 SD1.5 只有
                #   约 2/3 的图能过白底闸，单张的成功率就是这么低）。
                # 动作按钮行（对话里紧跟的交互按键，初始按阶段显示）
                with gr.Row(elem_classes="action-bar"):
                    btn_gen = gr.Button("生成图片", variant="primary", visible=init_btns["gen"]["visible"], elem_id="btn_gen")
                    btn_image_only = gr.Button("只出图", variant="secondary", scale=0, min_width=84,
                                               visible=init_btns["gen"]["visible"], elem_id="btn_image_only")
                    btn_model = gr.Button("生成 3D", variant="secondary", scale=0, min_width=104,
                                          visible=init_btns["model"]["visible"], elem_id="btn_model")
                    btn_work = gr.Button("开始工作", variant="secondary", elem_id="btn_work")
                    btn_refine = gr.Button("补充要求", variant="secondary", visible=init_btns["refine"]["visible"], elem_id="btn_refine")
                    btn_edit = gr.Button("按描述改图", variant="secondary", visible=init_btns["edit"]["visible"], elem_id="btn_edit")
                    btn_new = gr.Button("新建作品", variant="secondary", visible=init_btns["new"]["visible"], elem_id="btn_new")
                    btn_stl = gr.Button("导出 STL", variant="secondary", visible=init_btns["stl"]["visible"], elem_id="btn_stl")
                    # 「采用为参考图」：联网找图后必须确认 → 端到端 bug A 修
                    btn_adopt = gr.Button("采用为参考图", variant="primary",
                                         visible=init_btns.get("adopt", {"visible": False})["visible"],
                                         elem_id="btn_adopt")

                # ★★ 2026-12-08：候选图选择区 ★★
                #   原来候选图只以静态 <img> 塞在对话气泡里，**没法点** ——
                #   用户只能靠"生成建模"吃默认第 0 张。这里补一个真正的选择器：
                #   点缩略图 → 选中它（state.selected），选中项才允许建模。
                #   Gallery 的 select 事件本来就带 index，不需要额外按钮。
                cand_gallery = gr.Gallery(
                    label="候选图（点一张选中，选中后才能建模）",
                    show_label=True, columns=4, rows=1, height=210,
                    object_fit="cover", allow_preview=True,
                    preview=False,
                    visible=False, elem_id="cand_gallery",
                )
                cand_hint = gr.Markdown("", elem_id="cand_hint")

                # 「自动继续」心跳：**默认不跳**（active=False）。
                # 2026-09-23 踩坑：一开始写成常驻 active=True + 1 秒一跳，结果 Gradio 每秒
                # 都在这个事件上显示"处理中"加载指示，用户在页面上看到的就是**一直在弹** ✗。
                # 现在只有"图片就绪、布防生效"那几秒里才由布防方打开，跳完立刻自己关掉。
                # 延时一次性心跳：value = 配置里的等待秒数（布防后跳一次就自关）。
                # 绝不能用常驻 1 秒一跳 —— Gradio 会为每个事件显示"处理中"，界面看着一直在弹 ✗
                auto_timer = gr.Timer(value=float(conv.autopilot_cfg()["delay_sec"]), active=False)

            # 侧边栏（窄）
            with gr.Column(elem_classes="side-col", elem_id="workspace_details"):
                gr.HTML('<div class="side-panel-title">项目与设置</div>')
                sidebar = gr.HTML(build_sidebar(initial), elem_id="sidebar")

                with gr.Accordion("一键处理当前模型", open=False, elem_classes="workspace-menu"):
                    with gr.Row():
                        quick_action = gr.Dropdown(
                            choices=[("绑定骨骼", "给当前模型绑定骨骼"),
                                     ("生成贴图", "给当前模型贴图"),
                                     ("精修模型", "精修当前模型"),
                                     ("走路动作", "让当前模型做走路动画"),
                                     ("拆成两件（双销 + 3MF）", "拆成两件并做打印检查"),
                                     ("拆成三件（双销 + 3MF）", "拆成三件并做打印检查"),
                                     ("打印检查", "打印检查当前模型"),
                                     ("抠图（当前参考图）", "把当前参考图抠图"),
                                     ("换浅色背景", "给当前参考图换浅色背景"),
                                     ("高清放大（当前参考图）", "把当前参考图高清放大"),
                                     ("做一套表情包（当前参考图）", "把当前参考图做成一套表情包"),
                                     ("切掉底座", "切掉底座"),
                                     ("减面到 2 万", "减面到 2 万"),
                                     ("高度改成 120mm", "把高度改成 120 毫米")],
                            value="给当前模型绑定骨骼", label="选择操作", scale=3)
                        quick_run = gr.Button("开始", variant="primary", scale=1, elem_id="quick_run")
                    gr.Markdown("也可以直接在对话中说出要求。动画目前支持人形模板和预设动作；"
                                "拆件/打印检查是纯 CPU，6GB 也能跑。")

                with gr.Accordion("参考图修改", open=False, elem_classes="reference-panel"):
                    with gr.Row(elem_classes="reference-header"):
                        gr.HTML('<div class="reference-title"><strong>参考图建模</strong><span>添加图片后可在这里输入修改要求。</span></div>')
                    with gr.Row(elem_classes="input-row input-row-upload"):
                        edit_prompt = gr.Textbox(
                            placeholder="描述需要修改的内容", lines=1,
                            scale=8, min_width=120, show_label=False, container=False,
                            elem_id="edit_prompt")
                        # 2026-11-29：动作条里已有「修改图片」，这里不再重复
                        btn_edit_submit = gr.Button("按描述改图", variant="secondary",
                                                    scale=0, min_width=96, elem_id="btn_edit_submit")
                    # 2026-12-18：图片工坊（抠图换背景 / 局部重绘·消除）—— 接在旧「参考图修改」里，
                    # 不改旧布局；本机 ComfyUI：BiRefNet 抠图 + Z-Image masked inpaint。
                    gr.Markdown(
                        "---\n**图片工坊** · 抠图 / 换背景 / 局部重绘·消除 / 高清放大（本机 ComfyUI）  \n"
                        "在下方上传原图；局部重绘/消除请在图上涂抹要改的区域。"
                        "局部重绘约 17GB 显存（V100/≥16GB）；高清放大 RealESRGAN ×4（约 4s/512→2048）；6GB 笔记本抠图/换背景可试。",
                        elem_id="ws_help")
                    ws_editor = gr.ImageEditor(
                        label="原图 + 涂抹遮罩（局部重绘/消除：在图上涂抹；抠图/换背景：只上传原图）",
                        type="numpy", height=230, sources=["upload", "clipboard"],
                        brush=gr.Brush(colors=["#ff3b30"], color_mode="fixed", default_size=18),
                        eraser=gr.Eraser(default_size=18), elem_id="ws_editor")
                    ws_mode = gr.Radio(
                        choices=[("抠图（透明底 PNG）", "cutout"),
                                 ("换背景", "bg"),
                                 ("局部重绘 / 消除", "inpaint"),
                                 ("高清放大（×4）", "upscale")],
                        value="cutout", label="图片工坊操作", elem_id="ws_mode")
                    ws_prompt = gr.Textbox(
                        label="修改 / 消除内容（局部重绘用；留空=消除涂抹区域）",
                        placeholder="例如：把这里改成金属质感；留空=去掉涂抹的物体/瑕疵",
                        lines=1, elem_id="ws_prompt")
                    with gr.Row():
                        ws_bg_color = gr.ColorPicker(value="#f2ede2", label="背景颜色（换背景）",
                                                     elem_id="ws_bg_color")
                        ws_bg_img = gr.Image(label="自定义背景图（可选）", type="filepath",
                                             height=90, elem_id="ws_bg_img")
                    ws_run = gr.Button("执行图片工坊", variant="primary", elem_id="ws_run")
                    ws_out = gr.Image(label="结果预览", type="filepath", interactive=False,
                                      height=220, elem_id="ws_out")
                    ws_file = gr.File(label="下载结果（抠图为透明 PNG）", elem_id="ws_file")
                    ws_status = gr.Markdown("", elem_id="ws_status")

                # 2026-12-18：模板 / 一键同款（P0-3）——旧侧栏新折叠，五项模板 = 参数化工作流
                try:
                    from backend import templates as _tpl
                    _tpl_choices = _tpl.choices()
                    _tpl_prompt0 = _tpl.default_prompt("figure")
                    _tpl_desc0 = _tpl.markdown("figure")
                    _tpl_json0 = _tpl.to_json("figure")
                except Exception:
                    _tpl_choices = [("🧍 手办化", "figure")]
                    _tpl_prompt0 = ""
                    _tpl_desc0 = "模板加载失败"
                    _tpl_json0 = "{}"
                with gr.Accordion("模板 · 一键同款", open=False, elem_classes="template-panel",
                                  elem_id="template_panel"):
                    gr.Markdown("选模板 → 上传参考图或改提示词 → **一键同款**；结果进当前作品候选/对话/「我的资产」。",
                                elem_id="tpl_help")
                    tpl_pick = gr.Dropdown(choices=_tpl_choices, value="figure", label="模板",
                                           elem_id="tpl_pick")
                    tpl_desc = gr.Markdown(_tpl_desc0, elem_id="tpl_desc")
                    tpl_img = gr.Image(
                        label="参考图（手办化/抠图换背景/表情包；可留空用当前图）",
                        type="filepath", height=175, sources=["upload", "clipboard"], elem_id="tpl_img")
                    tpl_prompt = gr.Textbox(
                        label="提示词 / 同款说明（产品图 / 3D 摆件 / 手办化用，可改）",
                        value=_tpl_prompt0, lines=2, elem_id="tpl_prompt")
                    tpl_params = gr.Textbox(
                        label="高级参数 / 模板 JSON（可改 params：border、bg_color、captions、candidates、quality；可复制分享）",
                        value=_tpl_json0, lines=4, elem_id="tpl_params")
                    tpl_run = gr.Button("一键同款", variant="primary", elem_id="tpl_run")
                    tpl_status = gr.Markdown("", elem_id="tpl_status")

                # 2026-12-18：改模 · 版本（P0-6；P0-A ops 接旧 UI）——尺寸/切底/减面/材质/贴图/改名 + 版本回退
                try:
                    from backend import model_edit as _me
                    _me_versions, _me_active = _me.version_choices(initial, ensure=False)
                    _me_cmp_choices = [(lbl, vid) for lbl, vid in _me_versions if vid != _me_active]
                    _me_status0 = _me.status_text(initial, ensure=False)
                    _me_ops = list(_me.OPS)
                except Exception:
                    _me_versions, _me_active, _me_status0 = [], None, "改模暂不可用"
                    _me_cmp_choices = []
                    _me_ops = [("改尺寸（高度 mm）", "mesh.resize")]
                with gr.Accordion("改模 · 版本", open=False, elem_classes="template-panel model-edit-panel",
                                  elem_id="model_edit_panel"):
                    gr.Markdown("对**当前模型**改尺寸/切底/减面/材质/贴图/改名；每次改模存一版，可回退。"
                                "改完直接更新当前模型、查看器与 STL；旧模型首次改模会自动建 v001 基线。",
                                elem_id="me_help")
                    me_op = gr.Dropdown(choices=_me_ops, value="mesh.resize", label="改模操作",
                                        elem_id="me_op")
                    me_param = gr.Textbox(
                        value="120",
                        label="参数（改尺寸=高度 mm；切底=auto 或 mm；减面=目标面数/50%；材质=#颜色 [金属] [粗糙]；改名=新名字）",
                        lines=2, elem_id="me_param")
                    me_tex = gr.Image(label="贴图参考图（仅贴图操作）", type="filepath",
                                      height=155, sources=["upload", "clipboard"], elem_id="me_tex")
                    with gr.Row():
                        me_run = gr.Button("应用改模", variant="primary", elem_id="me_run")
                        me_refresh = gr.Button("刷新版本", size="sm", elem_id="me_refresh")
                    me_version = gr.Dropdown(choices=_me_versions, value=_me_active, label="版本",
                                             elem_id="me_version")
                    with gr.Row():
                        me_rollback = gr.Button("回退到所选版本", variant="secondary", elem_id="me_rollback")
                        me_undo = gr.Button("回退上一版", variant="secondary", elem_id="me_undo")
                    me_status = gr.Markdown(_me_status0, elem_id="me_status")
                    gr.Markdown("**并排对比**：选一个历史版本 vs 当前版本（两个小查看器 + 指标差异）。",
                                elem_id="me_cmp_help")
                    me_cmp = gr.Dropdown(choices=_me_cmp_choices, value=(_me_cmp_choices[-1][1] if _me_cmp_choices else None),
                                         label="对比版本（历史版本）", elem_id="me_cmp")
                    me_compare = gr.Button("并排对比（所选 vs 当前）", size="sm", elem_id="me_compare")
                    with gr.Row():
                        me_cmp_a = gr.Model3D(label="所选版本", height=160, elem_id="me_cmp_a")
                        me_cmp_b = gr.Model3D(label="当前版本", height=160, elem_id="me_cmp_b")
                    me_cmp_txt = gr.Markdown("", elem_id="me_cmp_txt")

                # ★ 2026-11-15：精度档一键选择。
                #   原来只能靠对话里说"高质量"来改，用户根本不知道有这个开关。
                #   现在四个档位直接点，写进 state.quality（生图）和
                #   state.auto_params.quality_3d（建模）两个位置 —— 它们本来
                #   分别被 conversation 的两条路径读。
                with gr.Accordion("画质与模型（当前生效）", open=True, elem_classes="generation-settings"):
                    with gr.Row(elem_classes="quality-bar"):
                        quality_radio = gr.Radio(
                            choices=["快速", "标准", "高质量", "极致"],
                            value=initial.get("quality") or "高质量",
                            label="生成质量",
                            show_label=True,
                            container=False,
                            elem_id="quality_radio",
                        )

                    with gr.Row(elem_classes="candidate-count-row"):
                        cand_count = gr.Slider(
                            minimum=1, maximum=9, step=1,
                            value=int((initial.get("preview_candidates") or 1)),
                            label="生成图片张数",
                            info="1–9 张；出图后点一张选中的再建模",
                            elem_id="cand_count")
                    # ★ 2026-11-15：模型切换。config 里有 5 个出图 + 5 个建模模型，
                    #   但之前只能改 config.json —— 界面上完全没有入口。
                    #   现在两个下拉直接从 config 拿候选，选了就写进 state，
                    #   conversation 里的 _pick_image_model / td_key 优先读 state。
                    _img_choices, _3d_choices = [], []
                    _img_def, _3d_def = "", ""
                    try:
                        from backend.model_info import display_name
                        _c = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
                        for _k, _v in ((_c.get("models") or {}).get("image") or {}).items():
                            _img_choices.append((display_name(_k, _v), _k))
                        for _k, _v in ((_c.get("models") or {}).get("3d") or {}).items():
                            if str(_k).lower().startswith('trellis'):
                                continue  # Runtime adapter is not implemented yet.
                            _3d_choices.append((display_name(_k, _v), _k))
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
                        btn_calib = gr.Button("校准本机耗时", variant="secondary",
                                              size="sm", elem_id="btn_calib")

                    calib_result = gr.Markdown("", elem_id="calib_result")
                    with gr.Row(elem_classes="model-bar"):
                        img_model_dd = gr.Dropdown(
                            choices=_img_choices, value=initial.get("image_model") or _img_def or None,
                            label="出图模型", show_label=True, container=True,
                            elem_id="img_model_dd", scale=1)
                        _selected_3d = initial.get("model_3d") or _3d_def or None
                        if _selected_3d not in {value for _, value in _3d_choices}:
                            _selected_3d = None
                        model_3d_dd = gr.Dropdown(
                            choices=_3d_choices, value=_selected_3d,
                            label="建模模型", show_label=True, container=True,
                            elem_id="model_3d_dd", scale=1)

                # ── 模型管理（2026-11-28）：单独下载 / 切换默认 / 删除 ──
                with gr.Accordion("模型管理", open=False, elem_classes="model-mgmt"):
                    from backend import model_ui as _model_ui
                    _mm_choices = _model_ui.choices()
                    model_mgmt_html = gr.HTML(_model_ui.panel_html((_mm_choices or [None])[0]), elem_id="model_mgmt")
                    model_mgmt_dd = gr.Dropdown(choices=_mm_choices, value=(_mm_choices or [None])[0],
                                                 label="", show_label=False, container=False,
                                                 elem_id="model_mgmt_dd")
                    with gr.Row(elem_classes="model-mgmt-actions"):
                        model_mgmt_use = gr.Button("设为默认", size="sm", variant="secondary")
                        model_mgmt_dl = gr.Button("下载模型套件", size="sm", variant="secondary")
                        model_mgmt_del = gr.Button("删除", size="sm", variant="stop")
                    model_confirm = gr.Checkbox(label="确认删除所选模型文件", value=False)
                    gr.Markdown("下载会安装所选类型的模型套件，可能包含多个模型。")
                    model_mgmt_msg = gr.Markdown("", elem_id="model_mgmt_msg")

        with gr.Accordion("当前模型 / STL", open=True, elem_id="current_artifacts"):
                # 3D 查看器（旧版同款 gr.Model3D，v3 改版漏移植）：
                # 建模完成后在这里展示 GLB，可拖动旋转/缩放
                # ★★ 2026-12-08 修（P0）：**Model3D / File 不能吃 gr.update()** ★★
                #   gradio 5.50 的这两个组件没有实现 gr.update 分支 —— postprocess 直接
                #   `FileData(path=str(value))`，收到 dict 就抛
                #     TypeError: expected str, bytes or os.PathLike object, not dict
                #   而 _update_ui() 恒返回 gr.update(visible=...)，于是**每一个**走
                #   `outputs=[state] + ui_outputs` 的入口（发送/生成图/生成3D/换模型/导STL/新建/上传参考图）
                #   在**序列化阶段**就整包失败 —— 服务端看不到异常，前端只表现为"点了没反应"。
                #   实测：客户端收到 8/16 个值后中断（Model3D 是第 4 个、File 是第 15 个输出）。
                #
                #   修法：这两个组件用普通属性，让 postprocess 自己处理 None
                #   （显隐交给 CSS/查看器自身的空态）。**不要**为了"隐藏"再换回 gr.update。
                viewer = gr.Model3D(
                    label="3D 模型（拖动旋转 · 滚轮缩放）",
                    value=init_glb if init_glb_ok else None,
                    height=320,
                    elem_id="glb_viewer",
                )

                # 导出 STL 后在这里给一个可点下载/可拖进切片软件的文件卡片
                # 默认 hidden：gr.File 即使 value=None 也会画一个空框，用户会觉得"一直在那里" ✗
                # 只有当前组真有 STL 时才显示（值由 _update_ui 按 state["stl_path"] 决定）
                # 同 viewer：gr.File 也不支持 gr.update（见上面 Model3D 的说明）。
                # 给 None 时尺寸为 0、不占位，等于"没导出之前不显示"。
                stl_file = gr.File(label="STL 文件（下载 / 拖进 Bambu）", value=init_stl if init_stl_ok else None,
                                   elem_id="stl_file")


        # ★ 2026-11-27：五项能力工作台挪到主区下方 —— 放在对话上方会让
        #   首屏变成"三个折叠面板 + 对话框"，而且和产物库重复（产物都进左列了）。
        from backend.capability_ui import render as render_capabilities
        with gr.Accordion("更多工具（也可以直接在对话中提出要求）", open=False, elem_classes="advanced-tools"):
            render_capabilities()


        with gr.Accordion("本地工具与诊断", open=False, elem_id="agent_mode_panel") as agent_mode_panel:
            gr.Markdown("**铸想本地工具** · 查看环境、版本与可用能力。"
                        "安装/更新不会在这里自动执行。\n\n"
                        "**本机增强能力已内置到铸想 Agent**：本机文件、运行应用、截屏、"
                        "网页搜索/抓取、Word/PPT/Excel/PDF 阅读、长期记忆、技能，以及可选终端。"
                        "可在对话里直接说“列一下桌面文件 / 读一下这份报告.docx / 截个屏”。")
            try:
                from backend import capability_catalog as _catalog
                agent_capabilities = gr.HTML(_catalog.html_cards(), elem_id="agent_capabilities")
            except Exception:
                agent_capabilities = gr.HTML("", visible=False)
            with gr.Row():
                local_status_btn = gr.Button("本机能力", size="sm", variant="secondary")
                ff_status_btn = gr.Button("状态", size="sm", variant="secondary")
                ff_doctor_btn = gr.Button("体检", size="sm", variant="secondary")
                ff_update_btn = gr.Button("检查更新", size="sm", variant="secondary")
                ff_verify_btn = gr.Button("验证", size="sm", variant="secondary")
            try:
                from backend import local_tools as _local_tools
                _shell_default = _local_tools.shell_enabled()
            except Exception:
                _shell_default = False
            local_shell = gr.Checkbox(
                label="允许 Agent 运行本机 PowerShell（高风险，默认关闭；命令仍需 confirm=true）",
                value=_shell_default, elem_id="local_shell")
            local_tools_out = gr.Markdown("等待开始", elem_id="local_tools_out")

        # 2026-12-06：原生作品库（直接读 projects/）
        gallery_panel = gr.HTML(gallery.gallery_html(), elem_id='gallery_panel')
        components = {
            name: val for name, val in locals().items()
            if not name.startswith("_") and name not in ("app", "components")
        }
        components["app_root"] = app
        _hw.wire(components)
        if callable(wire):
            wire(components)   # 必须在 with 块内绑定事件

    return app, components

# -*- coding: utf-8 -*-
"""右侧「当前项目」卡片（从 app.py 搬出来，2026-11-29）。

纯展示：输入 state，输出 HTML 字符串。不读全局、不发请求 —— 因此可以单独测试。
"""
from __future__ import annotations

from pathlib import Path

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

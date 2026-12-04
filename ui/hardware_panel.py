# -*- coding: utf-8 -*-
"""实时硬件读数条（GPU 利用率 / 显存 / 温度 / 功率 / 核心频率 + CPU）。

为什么单独一块
-------------
监控数据 `backend/monitor.py` 早就有（Studio 控制台一直在用），但**创作空间**里看不到：
跑图/建模时用户不知道显卡有没有在干活、显存够不够、是不是撞了功率墙。
这里挂一个 2 秒刷新的计时器，只更新自己的 HTML，不碰对话那 11 个输出。

显示规则：
  · 空闲时低调（灰字）；有 GPU 利用率或显存占用明显变化 → 高亮
  · 功率显示"当前/上限"，因为这台机器的崩溃史就是功率墙（V100 曾双卡变单卡）
  · 取不到值一律显示 "—"，不要拿 0 冒充
"""
from __future__ import annotations

import html


def _num(value, unit: str = "", digits: int = 0) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    text = f"{v:.{digits}f}" if digits else f"{v:.0f}"
    return f"{text}{unit}"


def render(stats: dict | None) -> str:
    """stats = backend.monitor.get_stats()；拿不到也要能渲染（全部 —）。"""
    s = stats or {}
    util = s.get("gpu")
    vram_used = s.get("vram_used_gb")
    vram_total = s.get("vram_total_gb")
    temp = s.get("gpu_temp")
    power = s.get("gpu_power_w")
    plimit = s.get("gpu_power_limit_w")
    clock = s.get("gpu_clock_mhz")
    cpu = s.get("cpu")
    ram_used = s.get("ram_used_gb")
    ram_total = s.get("ram_total_gb")

    busy = False
    try:
        busy = float(util or 0) >= 5 or float(vram_used or 0) >= 1.0
    except (TypeError, ValueError):
        busy = False

    vram_text = ("—" if vram_used is None or vram_total is None
                 else f"{_num(vram_used, '', 1)} / {_num(vram_total, '', 1)} GB")
    power_text = ("—" if not power else
                  (f"{_num(power, ' W', 0)}" if not plimit else
                   f"{_num(power, '', 0)} / {_num(plimit, ' W', 0)}"))
    cells = [
        ("GPU", _num(util, "%")),
        ("显存", vram_text),
        ("温度", _num(temp, "°C")),
        ("功率", power_text),
        ("核心", _num(clock, " MHz")),
        ("CPU", _num(cpu, "%")),
        ("内存", "—" if ram_used is None else
         f"{_num(ram_used, '', 1)} / {_num(ram_total, '', 1)} GB"),
    ]
    items = "".join(
        f'<span class="hw-cell"><i>{html.escape(name)}</i>'
        f'<b>{html.escape(value)}</b></span>'
        for name, value in cells
    )
    cls = "hw-strip hw-busy" if busy else "hw-strip"
    title = s.get("gpu_model") or "显卡未识别"
    return f'<div class="{cls}" title="{html.escape(str(title))}">{items}</div>'


def tick(stats: dict | None = None) -> str:
    """给 gr.Timer 用：每次返回最新 HTML。异常不打断页面。"""
    if stats is None:
        try:
            from backend import monitor
            stats = monitor.get_stats()
        except Exception as exc:          # 监控坏了不影响创作
            return (f'<div class="hw-strip"><span class="hw-cell"><i>监控</i>'
                    f'<b>不可用（{html.escape(type(exc).__name__)}）</b></span></div>')
    return render(stats)


def wire(components: dict, interval: float = 2.0):
    """挂计时器：独立输出，不和对话/生成的输出元数纠缠。"""
    import gradio as gr
    panel = components.get("hw_panel")
    if panel is None:
        return None
    timer = gr.Timer(value=interval, active=True)
    timer.tick(tick, inputs=None, outputs=[panel], api_name=False,
               show_progress="hidden", queue=False)
    return timer

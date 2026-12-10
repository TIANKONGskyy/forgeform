# -*- coding: utf-8 -*-
"""星枢本地栈体检：语言 / 图片 / 建模 三条能力是否真的能在这台机器上跑。

定位：星枢不是只做聊天，而是铸想的本地 AI 运行时。这个脚本只做“盘点 + 建议”，
不改配置、不加载模型；真正的加载仍由铸想按需串行调度（避免 6 GB 笔记本爆显存）。

用法：
    python tools/xingshu_doctor.py
    python tools/xingshu_doctor.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _http(url: str, timeout: float = 3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def _llm() -> dict:
    out = {"engine": "", "models": [], "service": False, "model": "", "metrics": {}}
    for name in ("llama-cuda", "llama-vulkan", "llama"):
        exe = ROOT / "runtime" / name / "llama-server.exe"
        if exe.is_file():
            out["engine"] = f"{name}/llama-server.exe"
            break
    mdir = ROOT / "models" / "llm"
    if mdir.is_dir():
        out["models"] = sorted(p.stem for p in mdir.glob("*.gguf"))
    try:
        health = _http("http://127.0.0.1:8090/health")
        out["service"] = True
        out["model"] = health.get("model") or ""
        try:
            out["metrics"] = _http("http://127.0.0.1:8090/metrics")
        except Exception:
            pass
    except Exception:
        pass
    return out


def _tier(vram_gb: float) -> dict:
    """家用笔记本的经验档位；只是建议，实际以装好的模型为准。"""
    if vram_gb and vram_gb < 8:
        return {"name": "6–8 GB 笔记本", "llm": "2B Q4",
                "image": "SD1.5（512–768）", "mesh": "Hunyuan3D 2mini 192–256",
                "order": "聊天 → 卸载 → 出图 → 卸载 → 建模"}
    if vram_gb < 12:
        return {"name": "8–12 GB 笔记本", "llm": "2B/4B Q4",
                "image": "SD1.5 或 Z-Image（768）", "mesh": "2mini 256",
                "order": "聊天 → 卸载 → 出图 → 卸载 → 建模"}
    if vram_gb < 20:
        return {"name": "12–16 GB 笔记本", "llm": "4B Q4",
                "image": "Z-Image Turbo（1024）", "mesh": "2mini / 2.1 384",
                "order": "聊天 → 卸载 → 出图 → 卸载 → 建模"}
    return {"name": "≥20 GB 台式/工作站", "llm": "4B–9B Q4",
            "image": "FLUX.2 / Z-Image（1024）", "mesh": "2.1 512",
            "order": "可并行出图/建模，仍建议聊天让出显存"}


def collect() -> dict:
    from backend import firstrun
    st = firstrun.status()
    m = st.get("machine") or {}
    stages = st.get("stages") or {}
    return {
        "hardware": {"gpu": m.get("gpu", ""), "vram_gb": m.get("vram_gb", 0),
                     "comfyui": m.get("comfyui", ""), "hy3dgen": m.get("hy3dgen", False),
                     "diffusers": m.get("diffusers", 0)},
        "llm": _llm(),
        "image": stages.get("image") or {},
        "mesh": stages.get("mesh") or {},
        "chat": stages.get("chat") or {},
        "tier": _tier(float(m.get("vram_gb") or 0)),
        "candidates": st.get("candidates") or [],
    }


def render(d: dict) -> str:
    hw, llm = d["hardware"], d["llm"]
    lines = [
        "星枢 · 本地 AI 栈体检",
        f"硬件：{hw['gpu'] or '未知'} / {hw['vram_gb']} GB 显存",
        "",
        f"言（LLM）：{'就绪' if d['chat'].get('ready') else '未就绪'} — {d['chat'].get('how', '')}",
        f"  引擎：{llm['engine'] or '未装'}",
        f"  模型：{', '.join(llm['models']) or '无'}",
        f"  服务：{'8090 在线，模型 ' + (llm['model'] or '未加载') if llm['service'] else '8090 未启动（铸想会按需拉起）'}",
        "",
        f"图（Image）：{'就绪' if d['image'].get('ready') else '未就绪'} — {d['image'].get('how', '')}",
        f"形（3D）：{'就绪' if d['mesh'].get('ready') else '未就绪'} — {d['mesh'].get('how', '')}",
        "",
        f"建议档位：{d['tier']['name']}",
        f"  语言 {d['tier']['llm']} · 图片 {d['tier']['image']} · 建模 {d['tier']['mesh']}",
        f"  显存顺序：{d['tier']['order']}",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="星枢本地栈体检（语言/图片/建模）")
    ap.add_argument("--json", action="store_true")
    ns = ap.parse_args(argv)
    d = collect()
    print(json.dumps(d, ensure_ascii=False, indent=2) if ns.json else render(d))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Agent tools: local video -> 3D Gaussian (shares outputs/gaussian with Studio)."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from . import local_tools
from .gs_jobs import GaussianJobs

ROOT = Path(__file__).resolve().parent.parent
_JOBS = None
_LOCK = threading.Lock()
QUALITIES = {"fast": "快速", "fine": "精细", "pro": "超清"}
VIDEO_EXT = (".mp4", ".mov", ".webm", ".m4v")


def _jobs() -> GaussianJobs:
    global _JOBS
    with _LOCK:
        if _JOBS is None:
            _JOBS = GaussianJobs(ROOT)
        return _JOBS


def _out() -> Path:
    return ROOT / "outputs" / "gaussian"


def _items(limit: int = 8) -> list[dict]:
    out = _out()
    rows = []
    if not out.is_dir():
        return rows
    for d in sorted((x for x in out.iterdir() if x.is_dir()), key=lambda x: x.stat().st_mtime, reverse=True):
        if not re.fullmatch(r"[0-9]{14}-[a-f0-9]{10}", d.name):
            continue
        try:
            r = json.loads((d / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append({
            "id": d.name,
            "mode": r.get("mode") or "object",
            "quality": r.get("quality") or "fast",
            "points": r.get("points"),
            "psnr": r.get("psnr"),
            "frames": r.get("frames"),
            "width": r.get("width"),
            "height": r.get("height"),
            "gaps": r.get("gaps_percent") or {},
            "viewer": f"http://127.0.0.1:7861/#gaussian?id={d.name}",
        })
        if len(rows) >= max(1, min(limit, 24)):
            break
    return rows


def gaussian_list(limit: int = 8) -> dict:
    try:
        rows = _items(int(limit))
    except (TypeError, ValueError):
        rows = _items(8)
    if not rows:
        return {"ok": True, "items": [], "summary": "还没有 3D 高斯结果；给我一段本机视频路径即可开始重建。"}
    latest = rows[0]
    more = f"；另有 {len(rows)-1} 个" if len(rows) > 1 else ""
    return {
        "ok": True,
        "items": rows,
        "summary": (f"最近 3D 高斯结果：{latest['id']}（{'场景' if latest.get('mode')=='scene' else '物体'} · {latest['points']} 高斯 · 留出 PSNR {latest['psnr']} dB"
                    f" · {QUALITIES.get(latest['quality'], latest['quality'])}）{more}。"
                    f"在 Studio「视频转高斯」查看，或打开 {latest['viewer']}"),
    }


def gaussian_rebuild(path: str, start: float = 0, duration: float = 6, quality: str = "fast", mode: str = "object") -> dict:
    try:
        start = float(start or 0)
        duration = float(duration or 6)
    except (TypeError, ValueError):
        return {"ok": False, "error": "起点/时长必须是数字"}
    quality = str(quality or "fast").strip().lower()
    mode = str(mode or "object").strip().lower()
    if quality not in QUALITIES:
        return {"ok": False, "error": "质量档只能是 fast / fine / pro"}
    if mode not in ("object", "scene"):
        return {"ok": False, "error": "重建模式只能是 object / scene"}
    if mode == "scene" and not (0 <= start <= 86400 and 8 <= duration <= 60):
        return {"ok": False, "error": "场景模式时长需在 8–60 秒"}
    if mode == "object" and not (0 <= start <= 86400 and 1 <= duration <= 12):
        return {"ok": False, "error": "时长需在 1–12 秒之间，起点 0–86400 秒"}
    try:
        p = local_tools._resolve(str(path or "").strip().strip('"').strip("'"), write=False)
    except Exception as exc:
        return {"ok": False, "error": f"视频路径不在允许范围：{exc}"}
    if p.suffix.lower() not in VIDEO_EXT or not p.is_file():
        return {"ok": False, "error": "请给本机 MP4 / MOV / WebM / M4V 视频文件路径"}
    try:
        count = p.stat().st_size
        with p.open("rb") as fp:
            job = _jobs().start(fp, count, start, duration, quality, mode)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except OSError as exc:
        return {"ok": False, "error": f"读取视频失败：{exc}"}
    return {
        "ok": True,
        "job": job,
        "summary": (f"已开始{'场景' if mode=='scene' else '物体'} 3D 高斯：{job.get('id')}（{QUALITIES[quality]} · {duration:g}s）。"
                    "训练在本机后台进行；完成后在 Studio「视频转高斯」查看，"
                    f"或打开 http://127.0.0.1:7861/#gaussian?id={job.get('id')}"),
    }


TOOLS = {
    "gaussian_rebuild": {
        "desc": "把本机视频片段重建为 3D 高斯（后台任务；物体 1–12s / 场景 8–60s；2GB 内；质量 fast/fine/pro）",
        "args": {"path": "str，本机视频路径", "start": "float 可选，起点秒", "duration": "float 可选，时长秒（物体默认 6，场景默认 20）", "quality": "str 可选，fast/fine/pro", "mode": "str 可选，object/scene"},
    },
    "gaussian_list": {
        "desc": "列出本机最近的视频转 3D 高斯结果（高斯数/PSNR/查看链接）",
        "args": {"limit": "int 可选"},
    },
}
TOOL_NAMES = tuple(TOOLS)


def dispatch(name: str, args: dict | None = None) -> dict:
    args = args or {}
    if not isinstance(args, dict):
        return {"ok": False, "error": "参数必须是对象"}
    try:
        if name == "gaussian_list":
            return gaussian_list(args.get("limit", 8))
        if name == "gaussian_rebuild":
            mode = args.get("mode", "object")
            return gaussian_rebuild(args.get("path", ""), args.get("start", 0),
                                    args.get("duration", 20 if mode == "scene" else 6),
                                    args.get("quality", "fast"), mode)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": False, "error": f"未知高斯工具：{name}"}

# -*- coding: utf-8 -*-
"""生成铸想的宣传视频：模型 360° 旋转 + 文字说明。

    python tools/make_promo_video.py

产物：docs/assets/promo/demo.mp4（6 秒，1280×720，H.264）
       docs/assets/promo/demo.gif（同内容，给 README 用）

用 matplotlib 的 CPU 渲染（不占显存，和建模可以同时跑）。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import trimesh
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

ROOT = Path(r"D:\ForgeForm-oss")
OUT = ROOT / "docs" / "assets" / "promo"
TMP = OUT / "_frames"
FPS = 24
SECONDS = 6
N = FPS * SECONDS        # 144 帧
W, H = 1280, 720

BG = (12 / 255, 16 / 255, 25 / 255)
MESH = "#b9c2cf"
ACCENT = "#9ce4da"


def load_mesh(path: str, target: int = 9000) -> trimesh.Trimesh:
    m = trimesh.load(path, force="mesh")
    if len(m.faces) > target:
        try:
            import fast_simplification
            v, f = fast_simplification.simplify(
                m.vertices.astype(np.float32), m.faces.astype(np.int32),
                1.0 - target / len(m.faces))
            m = trimesh.Trimesh(v, f, process=False)
        except Exception:
            m = m  # 简化失败就用原网格（慢一点但能跑）
    return m


def render_frames(mesh: trimesh.Trimesh) -> list[Path]:
    TMP.mkdir(parents=True, exist_ok=True)
    for f in TMP.glob("*.png"):
        f.unlink()

    # ★ glTF 是 **Y-up**，matplotlib 的 3D 轴是 Z-up。不转的话猫头鹰会躺倒
    #   （之前渲染出来像一块砖，就是这个原因，不是模型坏了）。
    #   绕 X 轴 +90°：Y → Z。
    mesh = mesh.copy()
    # 这个 +90° 是把 **Y-up 的 GLB** 扶正成 Z-up。喂进来的要是**已经 Z-up 的 STL**
    # 再转一次就变成仰面朝天（渲染出来是"看天"的视角，第一版猫就是这样）。
    # FORGEFORM_PROMO_NO_ROT=1 时跳过。
    if __import__("os").environ.get("FORGEFORM_PROMO_NO_ROT") != "1":
        rot = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
        mesh.apply_transform(rot)

    tris = mesh.vertices[mesh.faces]
    center = mesh.bounds.mean(axis=0)
    scale = 1.0 / max(mesh.extents)
    tris = (tris - center) * scale

    paths = []
    for i in range(N):
        t = i / N
        # 俯仰可调：趴卧类模型（例如蜷着的猫）从高角度会看成"一坨"，
        # 用 FORGEFORM_PROMO_ELEV 压低到 10–14° 才能看清头部和尾巴。
        _base_elev = float(__import__("os").environ.get("FORGEFORM_PROMO_ELEV", "18"))
        elev = _base_elev + 6 * np.sin(t * 2 * np.pi * 2)
        # 两种运动：
        #   · 默认整圈转（四面都完整的模型，例如狐狸）
        #   · FORGEFORM_PROMO_SWING=1 时绕正面来回摆。单图重建出来的模型
        #     背面常是一块平板（浮雕型），整圈转会露出那块平面，很难看。
        if __import__("os").environ.get("FORGEFORM_PROMO_SWING") == "1":
            _az0 = float(__import__("os").environ.get("FORGEFORM_PROMO_AZIM", "302"))
            _amp = float(__import__("os").environ.get("FORGEFORM_PROMO_SWING_AMP", "58"))
            azim = _az0 + _amp * np.sin(2 * np.pi * t)
        else:
            azim = 225 + 360 * t   # 225° 是正面；从 0° 起会先看到后背
        fig = plt.figure(figsize=(W / 100, H / 100), dpi=100, facecolor=BG)
        ax = fig.add_axes([0, 0, 1, 1], projection="3d", facecolor=BG)
        ax.set_axis_off()
        light = np.array([0.4, 0.6, 0.7])
        n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        ln[ln == 0] = 1
        shade = 0.35 + 0.65 * np.abs((n / ln) @ light)
        face = np.clip(np.array([0.73, 0.76, 0.81]) * shade[:, None], 0, 1)
        poly = Poly3DCollection(tris, facecolors=face, edgecolors="none", linewidths=0)
        ax.add_collection3d(poly)
        # 2026-11-16：取景收窄。原来 ±0.56 让模型只占画面中间一小块。
        # ±0.40 填满高度又不切耳朵/尾巴；换模型时用 FORGEFORM_PROMO_LIM 覆盖。
        _lim = float(__import__("os").environ.get("FORGEFORM_PROMO_LIM", "0.40"))
        ax.set_xlim(-_lim, _lim)
        ax.set_ylim(-_lim, _lim)
        ax.set_zlim(-_lim, _lim)
        ax.view_init(elev=elev, azim=azim)
        ax.set_box_aspect((1, 1, 1))
        # 底部文字（FORGEFORM_PROMO_NOCAP=1 时全部跳过 —— 宣传片里要自己排版，
        # 烧死的字幕会和新版式打架）
        import os as _os2
        if _os2.environ.get("FORGEFORM_PROMO_NOCAP") == "1":
            p = TMP / f"f{i:04d}.png"
            fig.savefig(p, facecolor=BG, dpi=100)
            plt.close(fig)
            continue
        # 底部文字
        fig.text(0.06, 0.09, "铸想 ForgeForm", color="white", fontsize=17,
                 fontweight="bold", family="Microsoft YaHei")
        fig.text(0.06, 0.05, "一句话 → 出图 → 建模 → 可打印 STL", color=ACCENT,
                 fontsize=12, family="Microsoft YaHei")
        fig.text(0.94, 0.09, "by ZYKT studio", color="#6d7891", fontsize=10,
                 ha="right", family="Microsoft YaHei")
        fig.text(0.94, 0.05, "github.com/TIANKONGskyy/forgeform", color="#6d7891",
                 fontsize=9, ha="right")
        p = TMP / f"f{i:04d}.png"
        fig.savefig(p, facecolor=BG, dpi=100)
        plt.close(fig)
        paths.append(p)
        if (i + 1) % 24 == 0:
            print(f"  帧 {i + 1}/{N}", flush=True)
    return paths


def encode(frames: list[Path]) -> None:
    mp4 = OUT / "demo.mp4"
    gif = OUT / "demo.gif"
    ffmpeg = shutil.which("ffmpeg") or r"D:\ffmpeg\bin\ffmpeg.exe"
    if not Path(ffmpeg).exists() and not shutil.which("ffmpeg"):
        print("  ✗ 没有 ffmpeg，跳过编码")
        return

    cmd = [ffmpeg, "-y", "-framerate", str(FPS), "-i", str(TMP / "f%04d.png"),
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
           "-vf", f"scale={W}:{H}", str(mp4)]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        print("  ✗ mp4 失败:", r.stderr[-400:])
    else:
        print(f"  mp4: {mp4}  {mp4.stat().st_size // 1024} KB")

    cmd2 = [ffmpeg, "-y", "-framerate", str(FPS), "-i", str(TMP / "f%04d.png"),
            "-vf", f"scale=720:-1:flags=lanczos,fps=15", "-loop", "0", str(gif)]
    r2 = subprocess.run(cmd2, capture_output=True, text=True, errors="replace")
    if r2.returncode == 0 and gif.exists():
        print(f"  gif: {gif}  {gif.stat().st_size // 1024} KB")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    # 用猫头鹰（形态最完整、没有薄片问题）
    src = ROOT / "outputs" / "e2e" / "final_stl.png"
    glb = None
    # trimmed_owl 是 trim_base 切过立板的版本（那个板是**竖直**的，
    # 底部尖峰检测切不到，但 tools/trim_base.py 单独跑过一次把它切掉了）
    # 试过 e2e_owl_trim：没有立板，但模型是**横躺**的（不是 Z-up），
    # 渲染出来像一块砖，反而更糟。trimmed_owl 至少是正着的，
    # 残留一块小背板 —— 这是 2mini 的真实产出，接受。
    # 2026-11-16：支持指定模型。原来写死猫头鹰两个候选 —— 想换封面就得改代码。
    # 现在 `--glb 路径` 优先，其次读环境变量 FORGEFORM_PROMO_GLB，最后才是旧候选。
    import os as _os
    _pick = ""
    for i, a in enumerate(sys.argv):
        if a == "--glb" and i + 1 < len(sys.argv):
            _pick = sys.argv[i + 1]
        elif a.startswith("--glb="):
            _pick = a.split("=", 1)[1]
    _pick = _pick or _os.environ.get("FORGEFORM_PROMO_GLB", "")
    if _pick:
        p = Path(_pick)
        if not p.is_absolute():
            p = ROOT / p
        if not p.exists():
            print(f"指定的模型不存在: {p}")
            return 1
        glb = p
    for cand in ("outputs/art/view/trimmed_owl.glb",
                 "outputs/art/e2e_owl_trim.glb"):
        if glb:
            break
        p = ROOT / cand
        if p.exists():
            glb = p
            break
    if not glb:
        print("找不到模型文件")
        return 1

    print(f"源模型: {glb}")
    mesh = load_mesh(str(glb))
    print(f"简化后: {len(mesh.faces):,} 面")
    print(f"渲染 {N} 帧...")
    frames = render_frames(mesh)
    print(f"编码...")
    encode(frames)
    print(f"\n输出: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

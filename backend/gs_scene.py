"""Scene-level video -> 3D Gaussian: COLMAP CPU poses + ForgeForm fast splat trainer.

Why this shape:
- Remy/KIRI (closed) uses phone AR poses + dense preview + cloud 3DGS. On this
  Windows + Tesla V100 (TCC) box there is no Vulkan, so Brush/OOOSplat's
  GPU-training path cannot run; the pure-PyTorch video 3DGS repo is too slow
  for scene training. COLMAP (CPU) + our fast PyTorch rasterizer works on TCC
  V100 with no CUDA extension build.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import cv2
import numpy as np

from . import gs_reconstruct as gs

ROOT = Path(__file__).resolve().parent.parent
COLMAP_URL = ("https://github.com/ooolabdev/ooosplat-colmap/releases/download/"
              "colmap-4.2.1-runtime.3/colmap-4.2.1-runtime.3-windows-x64-"
              "0e020cbd-run49536085548-attempt2.zip")
SCENE_FRAMES = {"fast": 40, "fine": 60, "pro": 80}


def progress(p, message):
    print(json.dumps({"progress": p, "message": message}, ensure_ascii=False), flush=True)


def _engine_root() -> Path:
    return ROOT / "runtime" / "engines" / "colmap"


def ensure_colmap() -> Path:
    """Find a local COLMAP (env/engine dir/PATH); download OOOSplat's CPU-capable runtime once."""
    env = (__import__("os").environ.get("FF_COLMAP") or "").strip().strip('"')
    if env and Path(env).is_file():
        return Path(env)
    for cand in (_engine_root() / "bin" / "colmap.exe", _engine_root() / "colmap.exe"):
        if cand.is_file():
            return cand
    onpath = shutil.which("colmap")
    if onpath:
        return Path(onpath)
    # First scene run: fetch COLMAP (~106MB), cached under runtime/engines.
    progress(1, "首次场景重建：下载本机 COLMAP（约 106MB，一次即可）")
    root = _engine_root()
    root.mkdir(parents=True, exist_ok=True)
    zpath = root / "colmap-runtime.zip"
    tmp = root / "_dl"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    last = None
    for url in (COLMAP_URL, COLMAP_URL.replace("https://github.com", "https://gh-proxy.com/https://github.com")):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ForgeForm-Scene/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r, zpath.open("wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    got += len(b)
                    if total:
                        progress(1 + int(3 * got / total), f"下载 COLMAP {got//1048576}/{total//1048576} MB")
            with zipfile.ZipFile(zpath) as z:
                z.extractall(tmp)
            exe = next(tmp.rglob("colmap.exe"), None)
            if not exe:
                raise RuntimeError("COLMAP 包里没找到 colmap.exe")
            src = exe.parent.parent
            for name in ("bin", "lib", "licenses"):
                p = src / name
                if p.exists():
                    target = root / name
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                    shutil.copytree(p, target)
            zpath.unlink(missing_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
            return ensure_colmap()
        except Exception as exc:
            last = exc
            zpath.unlink(missing_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
            continue
    raise ValueError("COLMAP 下载/解压失败；可手动下载 COLMAP 放到 runtime/engines/colmap/bin/colmap.exe，"
                     f"或设置 FF_COLMAP 指向 colmap.exe（{type(last).__name__}: {last}）")


def extract_frames(video, start, duration, images, count):
    """Extract evenly spaced frames with ffmpeg (handles phone rotation); fallback to OpenCV."""
    path = Path(video)
    with path.open("rb") as f:
        head = f.read(12)
    if head[:4] != bytes.fromhex("1a45dfa3") and head[4:8] not in (b"ftyp", b"moov", b"mdat", b"wide", b"free"):
        raise ValueError("无法读取视频，请选择本地 MP4、MOV 或 WebM")
    images.mkdir(parents=True, exist_ok=True)
    for old in images.glob("f_*.jpg"):
        old.unlink(missing_ok=True)
    fps = max(.5, min(15.0, count / max(1.0, float(duration))))
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        cmd = [ffmpeg, "-loglevel", "error", "-y", "-ss", f"{max(0,float(start)):.3f}",
               "-t", f"{float(duration):.3f}", "-i", str(path), "-an",
               "-vf", f"fps={fps:.6f},scale=1280:-2", "-q:v", "2",
               "-start_number", "1", str(images / "f_%03d.jpg")]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not list(images.glob("f_*.jpg")):
            raise ValueError("抽帧失败：" + (r.stderr or "")[-200:])
        return len(list(images.glob("f_*.jpg")))
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    if not cap.isOpened():
        raise ValueError("本机没有 ffmpeg，且 OpenCV 无法解码该视频")
    try:
        fps0 = cap.get(cv2.CAP_PROP_FPS) or 30
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        ts = [start + duration * i / max(1, count - 1) for i in range(count)]
        out = 0
        for t in ts:
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(max(0, int(t * fps0)), max(0, n - 1)))
            ok, img = cap.read()
            if not ok:
                continue
            h, w = img.shape[:2]
            if max(h, w) > 1280:
                sc = 1280 / max(h, w)
                img = cv2.resize(img, (round(w * sc), round(h * sc)), interpolation=cv2.INTER_AREA)
            cv2.imwrite(str(images / f"f_{out+1:03d}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
            out += 1
        return out
    finally:
        cap.release()


def _run(cmd, log, label):
    with log.open("a", encoding="utf-8", errors="replace") as f:
        f.write("\n$ " + " ".join(map(str, cmd)) + "\n")
        f.flush()
        r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=str(log.parent),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        tail = ""
        try:
            tail = log.read_text(encoding="utf-8", errors="replace")[-500:]
        except OSError:
            pass
        raise ValueError(f"COLMAP {label} 失败（exit {r.returncode}）{tail[-220:]}")


def run_colmap(colmap, folder, images):
    db = folder / "database.db"
    sparse = folder / "sparse"
    txt = folder / "model_txt"
    log = folder / "colmap.log"
    sparse.mkdir(exist_ok=True)
    txt.mkdir(exist_ok=True)
    base = [str(colmap)]
    _run(base + ["feature_extractor", "--database_path", str(db), "--image_path", str(images),
                 "--ImageReader.single_camera", "1", "--ImageReader.camera_model", "SIMPLE_RADIAL",
                 "--FeatureExtraction.use_gpu", "0", "--FeatureExtraction.max_image_size", "1600"], log, "特征提取")
    progress(8, "COLMAP 特征提取完成 · 开始序列匹配")
    _run(base + ["sequential_matcher", "--database_path", str(db), "--FeatureMatching.use_gpu", "0",
                 "--SequentialMatching.overlap", "12"], log, "序列匹配")
    progress(11, "COLMAP 匹配完成 · 增量式 SfM 定位")
    _run(base + ["mapper", "--database_path", str(db), "--image_path", str(images),
                 "--output_path", str(sparse)], log, "SfM 定位")
    models = [d for d in sparse.iterdir() if d.is_dir() and (d / "cameras.bin").is_file()] if sparse.is_dir() else []
    if not models:
        raise ValueError("COLMAP 没有定位出可用相机；请拍慢一点、保持纹理和重叠")
    model = max(models, key=lambda d: (d / "images.bin").stat().st_size)
    _run(base + ["model_converter", "--input_path", str(model), "--output_path", str(txt),
                 "--output_type", "TXT"], log, "模型导出")
    return model, txt


def parse_model(folder, images):
    """Read COLMAP TXT; scale so the reference camera sees points at depth ~1 (renderer range)."""
    txt = folder / "model_txt"
    cams = [l.split() for l in (txt / "cameras.txt").read_text(encoding="utf-8").splitlines()
            if l and not l.startswith("#")]
    if not cams:
        raise ValueError("COLMAP 模型里没有相机")
    c = cams[0]
    model, W, H = c[1], int(c[2]), int(c[3])
    p = [float(x) for x in c[4:]]
    if model in ("SIMPLE_RADIAL", "SIMPLE_PINHOLE", "RADIAL"):
        f, cx, cy = p[0], p[1], p[2]
    elif model in ("OPENCV", "FULL_OPENCV", "PINHOLE"):
        f, cx, cy = p[0], p[2], p[3]
    else:
        f, cx, cy = p[0], p[1], p[2]
    rows = [l for l in (txt / "images.txt").read_text(encoding="utf-8").splitlines()
            if l and not l.startswith("#")]
    imgs = []
    for i in range(0, len(rows) - 1, 2):
        q = rows[i].split()
        if len(q) < 10:
            continue
        qw, qx, qy, qz = map(float, q[1:5])
        tx, ty, tz = map(float, q[5:8])
        R = np.array([
            [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
            [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
            [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)],
        ])
        imgs.append((q[9], np.c_[R, [tx, ty, tz]]))
    imgs.sort(key=lambda x: x[0])
    if len(imgs) < 8:
        raise ValueError(f"COLMAP 只定位了 {len(imgs)} 个机位（至少 8 个）")
    names, P = [x[0] for x in imgs], np.stack([x[1] for x in imgs])
    xs, errs = [], []
    for l in (txt / "points3D.txt").read_text(encoding="utf-8").splitlines():
        if not l or l.startswith("#"):
            continue
        q = l.split()
        xs.append([float(q[1]), float(q[2]), float(q[3])])
        if len(q) > 7:
            errs.append(float(q[7]))
    X = np.array(xs, np.float32)
    ref = len(P) // 2
    z = X @ P[ref, :, :3].T + P[ref, :, 3]
    keep = z[:, 2] > 0.05
    X = X[keep]
    if len(X) < 50:
        raise ValueError("COLMAP 稀疏点不足；请避开纯色、反光、模糊画面")
    s = 1.0 / max(1e-6, float(np.median(z[keep, 2])))
    P[:, :, 3] *= s
    X = X * s
    frames = []
    for n in names:
        img = cv2.imread(str(images / n))
        if img is None:
            raise ValueError(f"无法读取抽帧 {n}")
        frames.append(img)
    K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
    return K, P, np.stack(frames), X, ref, float(np.mean(errs)) if errs else 0.0, len(X)


def run(video, start, duration, quality, folder=None):
    quality = str(quality or "fast").lower()
    if quality not in SCENE_FRAMES:
        raise ValueError("场景质量档只能是 fast/fine/pro")
    folder = Path(folder or Path(video).parent)
    images = folder / "scene_images"
    progress(1, "准备 COLMAP 与场景机位")
    colmap = ensure_colmap()
    count = SCENE_FRAMES[quality]
    n = extract_frames(video, start, duration, images, count)
    progress(6, f"抽取 {n} 帧 · COLMAP 特征与匹配（CPU，场景模式较慢）")
    model, txt = run_colmap(colmap, folder, images)
    progress(16, "读取 COLMAP 相机轨迹与稀疏点")
    K, P, frames, X, ref, error, npoints = parse_model(folder, images)
    pre = (K, P, frames, X, None, ref, error)
    gs.train(folder, frames, quality, precomputed=pre, scene=True)
    # Attach COLMAP metadata to the report.
    rp = folder / "report.json"
    report = json.loads(rp.read_text(encoding="utf-8"))
    report.update({"mode": "scene", "scene": {
        "engine": "COLMAP 4.2.1 CPU + ForgeForm splat trainer",
        "colmap_model": model.name,
        "registered": int(len(P)),
        "frames": int(n),
        "sparse_points": int(npoints),
        "mean_error_px": round(float(error), 3),
        "scale": "normalized (reference depth ~1)",
    }})
    rp.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


def main():
    if len(sys.argv) < 5:
        print("usage: gs_scene.py VIDEO START DURATION QUALITY", file=sys.stderr)
        return 2
    video, start, duration, quality = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
    try:
        run(video, start, duration, quality)
        return 0
    except ValueError as exc:
        progress(0, str(exc))
        return 2
    except Exception as exc:
        import traceback
        traceback.print_exc()
        progress(0, f"场景重建失败：{type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

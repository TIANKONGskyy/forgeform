# -*- coding: utf-8 -*-
"""端到端主链路真跑（2026-12-08，4.6.16 验收用）。

不是单测、不是冒烟：按 docs/PRODUCT-SPEC.md §3.2 的验收标准，
把「需求 → 出图 → 选图 → 建模 → STL」这条链**真跑一遍**，每步记耗时和产物。

跑法（必须清 PYTHONPATH，否则会串进别的环境的包）：
    cd D:\\ForgeForm-oss
    PYTHONPATH= PYTHONIOENCODING=utf-8 D:\\miniconda3\\python.exe tools/probe_e2e.py
    ... --skip-mesh      只跑到出图（建模要几分钟~十几分钟）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "outputs" / "probe"
OUT.mkdir(parents=True, exist_ok=True)
R: list[dict] = []


def rec(step: str, ok: bool, sec: float = 0.0, detail: str = "", **extra) -> None:
    R.append({"step": step, "ok": bool(ok), "sec": round(sec, 1),
              "detail": str(detail)[:500], **extra})
    print(f"  {'OK ' if ok else 'FAIL'} {step:<28}{sec:>8.1f}s  {str(detail)[:150]}", flush=True)


def _cfg() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-mesh", action="store_true")
    ap.add_argument("--quality", default="标准")
    ap.add_argument("--prompt", default="一个简单的圆柱形笔筒，四分之三侧面，单物体，纯白背景")
    args = ap.parse_args()

    cfg = _cfg()
    stages = cfg.get("stages") or {}
    img_key = (stages.get("image") or {}).get("default_model", "")
    td_key = (stages.get("3d") or {}).get("default_model", "")
    print(f"[e2e] 版本={(ROOT / 'VERSION').read_text(encoding='utf-8').strip()} "
          f"出图模型={img_key} 3D模型={td_key} 档位={args.quality}", flush=True)

    # ── 1. 配置自检：默认模型在 config 里存在，且权重在本机 ──
    t0 = time.time()
    try:
        from backend import env as _env
        cfg = _env.normalize_config_paths(_cfg())   # paths 里是 ${COMFYUI_DIR}，必须展开后再用
        image_models = (cfg.get("models") or {}).get("image") or {}
        present = img_key in image_models
        weights = []
        mcfg = image_models.get(img_key) or {}
        ck = mcfg.get("checkpoint")
        if ck and not mcfg.get("path"):
            comfy_models = Path((cfg.get("paths") or {}).get("models") or "")
            if comfy_models.is_dir():
                weights = [str(p) for p in comfy_models.rglob(ck)][:2]
        rec("config.default_image_model", present and (bool(weights) or bool(mcfg.get("path"))),
            time.time() - t0,
            f"{img_key}: checkpoint={ck} 找到={weights or mcfg.get('path')}")
    except Exception as e:
        rec("config.default_image_model", False, time.time() - t0, f"{type(e).__name__}: {e}")

    # ── 2. 提示词扩写（不加载模型时的兜底模板也必须给出英文主体）──
    t0 = time.time()
    try:
        from backend import describer
        safe = describer._safe_english_template(args.prompt)
        ok = bool(safe) and not describer._has_cn(safe)
        rec("prompt.fallback_template", ok, time.time() - t0, safe[:160])
    except Exception as e:
        rec("prompt.fallback_template", False, time.time() - t0, f"{type(e).__name__}: {e}")

    # ── 3. 出图（真入口 Pipeline.generate_images）──
    from backend.pipeline import Pipeline
    pipe = Pipeline(str(ROOT / "config.json"))
    img_path: Path | None = None
    t0 = time.time()
    try:
        res = pipe.generate_images(args.prompt, count=1, model_key=img_key,
                                   quality_name=args.quality,
                                   resolution="1024×1024", skip_cache=True)
        okr = [r for r in (res or []) if getattr(r, "success", False) and getattr(r, "output_path", "")]
        dt = time.time() - t0
        if not okr:
            err = getattr(res[0], "error", "") if res else "无结果"
            rec("image.generate", False, dt, f"失败: {err}")
        else:
            p = Path(okr[0].output_path)
            from PIL import Image
            with Image.open(p) as im:
                size = im.size
            mode = im.mode
            img_path = p
            # SPEC 验收：15-40s 出 1 张；512² 或 1024² 均可，但必须能打开
            rec("image.generate", p.stat().st_size > 10_000, dt,
                f"{p.name} {size[0]}x{size[1]} {mode} {p.stat().st_size // 1024} KB")
    except Exception as e:
        rec("image.generate", False, time.time() - t0, f"{type(e).__name__}: {e}")
        img_path = None

    # ── 4. 建模（真入口 Pipeline.generate_3d，默认 3D 模型）──
    if args.skip_mesh:
        rec("mesh.generate", False, 0, "跳过（--skip-mesh）")
    elif not img_path:
        rec("mesh.generate", False, 0, "跳过（没有图）")
    else:
        import trimesh
        t0 = time.time()
        try:
            r = pipe.generate_3d(model_key=td_key, quality_name=args.quality,
                                 image_path=str(img_path))
            dt = time.time() - t0
            if not (r and getattr(r, "success", False) and getattr(r, "output_path", "")):
                rec("mesh.generate", False, dt, f"失败: {getattr(r, 'error', '')}")
            else:
                glb = Path(r.output_path)
                m = trimesh.load(str(glb), force="mesh")
                rec("mesh.generate", glb.stat().st_size > 1_000_000, dt,
                    f"{glb.name} {len(m.faces):,}面 水密={m.is_watertight} "
                    f"{glb.stat().st_size // 1024} KB")
                # ── 5. STL 导出 ──
                t1 = time.time()
                try:
                    stl = pipe.export_stl(str(glb), target_size_mm=80.0,
                                          optimize_preset="print_ready")
                    d1 = time.time() - t1
                    ok = bool(stl and stl.success and stl.output_path)
                    if ok:
                        sp = Path(stl.output_path)
                        sm = trimesh.load(str(sp), force="mesh")
                        rec("stl.export", sp.stat().st_size > 0, d1,
                            f"{sp.name} {sp.stat().st_size // 1024} KB 水密={sm.is_watertight} "
                            f"包围盒={[round(float(x), 1) for x in sm.bounding_box.extents]}")
                    else:
                        rec("stl.export", False, d1, "没有产物")
                except Exception as e:
                    rec("stl.export", False, time.time() - t1, f"{type(e).__name__}: {e}")
        except Exception as e:
            rec("mesh.generate", False, time.time() - t0, f"{type(e).__name__}: {e}")
            traceback.print_exc()

    # ── 6. 作品库：有 GLB 的作品必须出现在卡片里、没有任何产物的空目录不该占屏 ──
    t0 = time.time()
    try:
        from backend import gallery
        html_str = gallery.gallery_html(limit=24)
        cards = html_str.count("ff-g-card")
        # 目录里真实有 glb 的数量（最近 24 个）
        dirs = sorted((x for x in gallery.PROJECTS.iterdir() if x.is_dir()),
                      key=lambda x: x.stat().st_mtime, reverse=True)[:24]
        with_glb = sum(1 for d in dirs if (d / "model.glb").is_file())
        rec("gallery.render", cards > 0, time.time() - t0,
            f"卡片={cards} 其中目录内有GLB={with_glb} （卡片数远大于GLB数=空壳占屏）")
    except Exception as e:
        rec("gallery.render", False, time.time() - t0, f"{type(e).__name__}: {e}")

    fails = [x for x in R if not x["ok"]]
    (OUT / "e2e.json").write_text(json.dumps(R, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[e2e] {len(R) - len(fails)}/{len(R)} 通过 | 明细 {OUT / 'e2e.json'}", flush=True)
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())

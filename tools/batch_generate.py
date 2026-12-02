# -*- coding: utf-8 -*-
"""离线批量生成：给一份清单，一晚上跑出一批模型（2026-12-02）。

借鉴 DeepInfer 的"离线推理"定位：交互式界面适合一件件做，批量场景（给评委挑、
备选方案、数据集）应该能挂机跑。

用法
----
    # 1) 写一个清单 batch.json
    [
      {"id": "mug",   "prompt": "一个白色陶瓷马克杯", "size_mm": 90},
      {"id": "pen",   "prompt": "直径 90mm 的六边形笔筒", "size_mm": 90},
      {"id": "stand", "prompt": "立式手机支架，倾角 60 度", "size_mm": 100}
    ]

    # 2) 跑（默认 2mini + 快速档，单件约 2 分钟）
    python tools/batch_generate.py batch.json --out batch_out

    # 断点续跑：已经成功的 id 自动跳过
    python tools/batch_generate.py batch.json --out batch_out

产物
----
    batch_out/
      manifest.json          每件的耗时/产物路径/面数/水密
      <id>/image.png
      <id>/model.glb
      <id>/model.stl
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys

sys.path.insert(0, str(ROOT))


def _load_items(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        data = data.get("items") or []
    out = []
    for i, it in enumerate(data):
        if isinstance(it, str):
            it = {"prompt": it}
        it.setdefault("id", f"item{i+1:02d}")
        out.append(it)
    return out


def _mesh_info(glb: Path) -> dict:
    try:
        import trimesh
        m = trimesh.load(str(glb), force="mesh")
        dims = [round(float(x), 1) for x in (m.bounds[1] - m.bounds[0])]
        return {"faces": int(len(m.faces)), "watertight": bool(m.is_watertight),
                "dims_mm": dims}
    except Exception as e:
        return {"error": str(e)[:100]}


def run_one(pipe, item: dict, outdir: Path) -> dict:
    from backend import reproducible

    t0 = time.time()
    res = {"id": item["id"], "prompt": item.get("prompt", "")}
    d = outdir / item["id"]
    d.mkdir(parents=True, exist_ok=True)

    seed = int(item.get("seed") or (reproducible.seed() if reproducible.enabled() else -1))
    imgs = pipe.generate_images(
        item.get("prompt", ""), count=1,
        model_key=item.get("image_model") or "z_image",
        quality_name=item.get("image_quality") or "快速",
        resolution=item.get("resolution") or "1024×1024",
        seed=seed,
    )
    ok_img = bool(imgs) and getattr(imgs[0], "success", False)
    res["image"] = {"ok": ok_img, "seconds": round(time.time() - t0, 1), "seed": seed}
    if not ok_img:
        res["error"] = "出图失败"
        return res
    img = Path(imgs[0].output_path)
    (d / "image.png").write_bytes(img.read_bytes())

    t1 = time.time()
    r3 = pipe.generate_3d(
        item.get("model_3d") or "hunyuan_mini",
        item.get("quality_3d") or "快速",
        str(img),
        max_facenum=int(item.get("max_facenum") or 150000),
        seed=seed,
    )
    ok3 = bool(getattr(r3, "success", False)) and getattr(r3, "output_path", "")
    res["3d"] = {"ok": bool(ok3), "seconds": round(time.time() - t1, 1)}
    if not ok3:
        res["error"] = "建模失败"
        return res
    glb = Path(r3.output_path)
    (d / "model.glb").write_bytes(glb.read_bytes())
    res["3d"].update(_mesh_info(d / "model.glb"))

    t2 = time.time()
    try:
        stl = pipe.export_stl(str(d / "model.glb"),
                              target_size_mm=float(item.get("size_mm") or 90))
        path = stl if isinstance(stl, str) else getattr(stl, "output_path", "")
        if path and Path(path).is_file():
            (d / "model.stl").write_bytes(Path(path).read_bytes())
            res["stl"] = {"ok": True, "seconds": round(time.time() - t2, 1),
                          "mb": round((d / "model.stl").stat().st_size / 1024 / 1024, 1)}
    except Exception as e:
        res["stl"] = {"ok": False, "error": str(e)[:100]}

    res["seconds"] = round(time.time() - t0, 1)
    res["ok"] = bool(res.get("3d", {}).get("ok"))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("items", help="JSON 清单路径")
    ap.add_argument("--out", default="batch_out")
    ap.add_argument("--limit", type=int, default=0)
    ns = ap.parse_args()

    items = _load_items(Path(ns.items))
    if ns.limit:
        items = items[: ns.limit]
    out = Path(ns.out)
    out.mkdir(parents=True, exist_ok=True)
    mf = out / "manifest.json"
    done: dict[str, dict] = {}
    if mf.is_file():
        try:
            done = {r["id"]: r for r in json.loads(mf.read_text(encoding="utf-8"))}
        except Exception:
            done = {}

    from backend.pipeline import Pipeline
    pipe = Pipeline(str(ROOT / "config.json"))

    for i, item in enumerate(items, 1):
        if done.get(item["id"], {}).get("ok"):
            print(f"[{i}/{len(items)}] {item['id']} 已完成，跳过")
            continue
        print(f"[{i}/{len(items)}] {item['id']} ← {item.get('prompt','')[:40]}")
        try:
            res = run_one(pipe, item, out)
        except Exception:
            res = {"id": item["id"], "ok": False, "error": traceback.format_exc()[-300:]}
        done[item["id"]] = res
        mf.write_text(json.dumps(list(done.values()), ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"    {'✓' if res.get('ok') else '✗'} {res.get('seconds','?')}s {res.get('error','')}")

    ok = sum(1 for r in done.values() if r.get("ok"))
    print(f"\n完成 {ok}/{len(done)}，清单：{mf}")
    return 0 if ok == len(done) else 1


if __name__ == "__main__":
    raise SystemExit(main())

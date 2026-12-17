"""动作工坊的 MediaPipe 素材包：默认不随一键安装包下载，首次使用时按需拉取。

ui/perform/mp 约占 35MB 原始体积（压缩后约 20MB），是一键包体积的 85%；
把它拆成 forgeform-motion-<tag>.zip，按需下载后，一键下载从 ~23MB 降到 ~3MB。
"""
from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = "https://zykt.space/downloads/forgeform-latest.json"
FILES = [
    "mp/vision_bundle.js",
    "mp/wasm/vision_wasm_internal.js",
    "mp/wasm/vision_wasm_internal.wasm",
    "mp/wasm/vision_wasm_nosimd_internal.js",
    "mp/wasm/vision_wasm_nosimd_internal.wasm",
    "mp/hand_landmarker.task",
    "mp/face_landmarker.task",
]


def _tag(root: Path) -> str:
    try:
        v = (root / "VERSION").read_text(encoding="utf-8").strip()
        return v if v.startswith("v") else "v" + v
    except OSError:
        return "v" + (ROOT / "VERSION").read_text(encoding="utf-8").strip().lstrip("v")


def _target(root: Path) -> Path:
    return root / "ui" / "perform" / "mp"


def status(root: Path) -> dict:
    root = Path(root)
    missing = [f for f in FILES if not (root / "ui" / "perform" / f).is_file()]
    return {"ok": True, "present": not missing, "missing": missing, "files": len(FILES)}


def _entry(root: Path) -> tuple[str, dict]:
    tag = _tag(root)
    name = f"forgeform-motion-{tag}.zip"
    try:
        sys.path.insert(0, str(root / "boot"))
        import ff_boot  # type: ignore
        r = ff_boot._req(MANIFEST, timeout=8)
        if r.status_code == 200:
            p = (r.json() or {}).get("motion_pack") or {}
            if p.get("url"):
                return name, p
    except Exception:
        pass
    return name, {}


def ensure(root: Path, conns: int = 1) -> dict:
    root = Path(root)
    st = status(root)
    if st["present"]:
        return {"ok": True, "present": True, "downloaded": False, "message": "动作追踪素材已就绪"}
    sys.path.insert(0, str(root / "boot"))
    import ff_boot  # type: ignore

    name, entry = _entry(root)
    tag = _tag(root)
    gh = f"https://github.com/TIANKONGskyy/forgeform/releases/download/{tag}/{name}"
    gp = f"https://gh-proxy.com/{gh}"
    urls = [
        f"https://gitee.com/zyktspace/forgeform/releases/download/{tag}/{name}",
        gp,
        gh,
        entry.get("url") or f"https://zykt.space/downloads/{name}",
    ]
    if entry.get("gitee"):
        urls.insert(1, entry["gitee"])
    if entry.get("github"):
        urls.append(entry["github"])
    urls = list(dict.fromkeys(u for u in urls if u))
    expected = str(entry.get("sha256") or "").lower()
    downloads = root / "runtime" / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    pack = downloads / name
    tmp = root / "runtime" / "motion-pack-tmp"
    last = None
    for url in urls:
        size, ranges = ff_boot._head(url)
        if size <= 0:
            continue
        try:
            ff_boot._download(url, pack, size, ranges, conns=conns)
            if expected and ff_boot._sha256(pack) != expected:
                raise ValueError("SHA256 不匹配")
            with zipfile.ZipFile(pack) as z:
                if z.testzip() is not None:
                    raise ValueError("素材包损坏")
                for n in z.namelist():
                    if n.startswith("/") or ".." in Path(n).parts:
                        raise ValueError("素材包路径不安全")
                shutil.rmtree(tmp, ignore_errors=True)
                z.extractall(tmp)
            src = tmp / "mp"
            if not src.is_dir():
                raise ValueError("素材包缺少 mp 目录")
            dst = _target(root)
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst)
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                pack.unlink()
            except OSError:
                pass
            st2 = status(root)
            if not st2["present"]:
                raise ValueError("素材不完整：" + ",".join(st2["missing"]))
            return {"ok": True, "present": True, "downloaded": True, "message": "动作追踪素材已下载"}
        except Exception as exc:
            last = exc
            try:
                pack.unlink(missing_ok=True)
            except OSError:
                pass
    raise ValueError(f"动作追踪素材下载失败：{type(last).__name__}: {last}")

"""Install the small CPU foreground model without trusting a mirror's bytes."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.mirrors import gh_urls
from tools.network_route import urlopen

URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"
SHA256 = "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"
SIZE = 4574861


def install(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    dest = root / "u2netp.onnx"
    if dest.exists():
        if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == SHA256:
            return dest
        raise RuntimeError("已有轻量分割模型校验失败，请检查该文件")
    for url in gh_urls(URL):
        tmp = None
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "ForgeForm"})
            with urlopen(request, timeout=10) as response, tempfile.NamedTemporaryFile(dir=root, delete=False) as output:
                tmp = Path(output.name)
                digest = hashlib.sha256()
                count = 0
                while True:
                    block = response.read(65536)
                    if not block:
                        break
                    count += len(block)
                    if count > SIZE:
                        raise ValueError("分割模型文件过大")
                    digest.update(block)
                    output.write(block)
            if count != SIZE or digest.hexdigest() != SHA256:
                raise ValueError("分割模型校验失败")
            # Do not replace a file created by another installer concurrently.
            try:
                os.link(tmp, dest)
            except FileExistsError:
                if hashlib.sha256(dest.read_bytes()).hexdigest() != SHA256:
                    raise RuntimeError("已有轻量分割模型校验失败")
            return dest
        except (OSError, ValueError) as exc:
            print(f"分割模型下载源失败：{type(exc).__name__}", flush=True)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    raise RuntimeError("无法下载轻量分割模型；图片仍可生成，原图会被保留")


if __name__ == "__main__":
    target = Path(os.environ.get("U2NET_HOME") or Path.home() / ".u2net")
    print("轻量主体分离模型已就绪：", install(target), flush=True)

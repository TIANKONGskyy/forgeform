"""Policy for automatic actions against potentially shared local services."""
import os


def _config_keep_models() -> bool | None:
    """读 config.json → runtime.keep_models。

    2026-12-05 加：原来 allow_shared_release() 只看环境变量，
    而安装器生成的 config 里 runtime.keep_models 默认是 **false**
    （明确表示"不保留对话模型"），策略却完全忽略它 →
    6GB 机器上 Ollama 永远占着 1.7GB 显存，出图被迫走 CPU offload。

    返回 True（要保留）/ False（可释放）/ None（配置里没写）。
    """
    try:
        import json
        from pathlib import Path
        cfg_path = Path(__file__).resolve().parent.parent / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        val = (cfg.get("runtime") or {}).get("keep_models")
        if isinstance(val, bool):
            return val
    except Exception:
        pass
    return None


def allow_shared_release() -> bool:
    """Require an explicit opt-in before unloading another service's models.

    显式 opt-in 的两种方式（任一即可）：
      1. 环境变量 FORGEFORM_ALLOW_SHARED_RELEASE=1
      2. config.json → runtime.keep_models = false
         （安装器写的默认值就是 false，表示"不需要常驻"）
    """
    if os.environ.get("FORGEFORM_ALLOW_SHARED_RELEASE", "").strip().lower() in ("1", "true", "yes"):
        return True
    if _config_keep_models() is False:
        return True
    return False


def allow_shared_stop() -> bool:
    """Stopping an external service requires an additional explicit opt-in."""
    return allow_shared_release() and os.environ.get("FORGEFORM_ALLOW_SHARED_STOP", "").strip().lower() in ("1", "true", "yes")


def comfy_queue_idle(port: int) -> bool:
    """Fail closed if an external ComfyUI queue is busy or cannot be read."""
    try:
        import requests
        response = requests.get(f"http://127.0.0.1:{int(port)}/queue", timeout=3)
        response.raise_for_status()
        queue = response.json()
        return (isinstance(queue, dict)
                and all(isinstance(queue.get(k), list) for k in ("queue_running", "queue_pending"))
                and not queue["queue_running"] and not queue["queue_pending"])
    except Exception:
        return False

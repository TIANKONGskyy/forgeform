"""Policy for automatic actions against potentially shared local services."""
import os


def allow_shared_release() -> bool:
    """Require an explicit opt-in before unloading another service's models."""
    return os.environ.get("FORGEFORM_ALLOW_SHARED_RELEASE", "").strip().lower() in ("1", "true", "yes")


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

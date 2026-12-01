"""Run one direct 3D job in an existing compatible Python environment."""
from __future__ import annotations

import json
import sys


def main() -> int:
    payload = json.load(sys.stdin)
    from .direct import DirectBackend

    backend = DirectBackend(payload["config"])
    try:
        paths = backend._run_3d(payload["params"])
        print("FORGEFORM_WORKER_RESULT " + json.dumps([str(p) for p in paths]), flush=True)
        return 0
    finally:
        backend.close()


if __name__ == "__main__":
    raise SystemExit(main())

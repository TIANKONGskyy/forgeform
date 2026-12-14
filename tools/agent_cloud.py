# -*- coding: utf-8 -*-
"""Agent 云端 API 连接 CLI。

    python tools/agent_cloud.py status
    python tools/agent_cloud.py set --base https://api.example.com/v1 --model model-x [--key sk-...]
    python tools/agent_cloud.py test
    python tools/agent_cloud.py off
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    st = sub.add_parser("set")
    st.add_argument("--base", required=True)
    st.add_argument("--model", required=True)
    st.add_argument("--key", default="")
    st.add_argument("--probe", action="store_true")
    sub.add_parser("test")
    sub.add_parser("off")
    ns = ap.parse_args(argv)
    from backend import agent_cloud

    if ns.cmd == "set":
        r = agent_cloud.configure(ns.base, ns.model, ns.key)
        if r.get("ok") and ns.probe:
            r["probe"] = agent_cloud.probe()
    elif ns.cmd == "test":
        r = agent_cloud.probe()
    elif ns.cmd == "off":
        r = agent_cloud.use_local()
    else:
        r = agent_cloud.status()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

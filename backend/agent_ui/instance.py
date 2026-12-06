# -*- coding: utf-8 -*-
"""Agent 通道 · 实例身份与占用（2026-12-06）。

场景纠正：**本地 Agent 用本地铸想**，而且是「不同 Agent 用不同铸想实例」，
不是远程调用。所以需要：
  · 每个铸想进程有自己的 instance_id（端口 + PID + 启动时间）；
  · 本地发现文件 `runtime/agent-instances/<port>.json`，Agent 按端口/别名挑实例；
  · **一个实例同一时刻只归一个 Agent**（claim / release），避免两个 Agent 抢同一个项目；
  · 所有日志与事件带 instance / agent 字段，混跑时也分得清。
"""
from __future__ import annotations

import json
import os
import socket
import time
import threading
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RUNTIME = ROOT / "runtime"
INSTANCES_DIR = RUNTIME / "agent-instances"

STARTED_AT = time.strftime("%Y-%m-%dT%H:%M:%S")
INSTANCE_ID = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def _port() -> int:
    try:
        return int(os.environ.get("FOUNDRY_PORT", "7860"))
    except ValueError:
        return 7860


def identity() -> dict:
    return {
        "instance_id": INSTANCE_ID,
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "port": _port(),
        "started_at": STARTED_AT,
        "app": (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        if (ROOT / "VERSION").is_file() else "",
    }


# ── 占用（一个实例同一时刻只归一个 Agent）─────────────────────────
_LOCK: dict = {"agent_id": "", "since": "", "note": ""}
_CLAIM_MUTEX = threading.RLock()


def claim(agent_id: str, note: str = "") -> dict:
    agent_id = (agent_id or "").strip()
    if not agent_id:
        raise ValueError("agent_id 不能为空")
    with _CLAIM_MUTEX:
        if _LOCK["agent_id"] and _LOCK["agent_id"] != agent_id:
            raise PermissionError(f"实例已被 {_LOCK['agent_id']} 占用（{_LOCK['since']}），先让它 release")
        _LOCK.update({"agent_id": agent_id, "since": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note})
        publish_state()
        return dict(_LOCK)


def release(agent_id: str = "") -> dict:
    agent_id = (agent_id or "").strip()
    with _CLAIM_MUTEX:
        if _LOCK["agent_id"] and _LOCK["agent_id"] != agent_id:
            raise PermissionError(f"实例归 {_LOCK['agent_id']}，{agent_id or '空身份'} 无权释放")
        _LOCK.update({"agent_id": "", "since": "", "note": ""})
        publish_state()
        return dict(_LOCK)


def owner() -> dict:
    with _CLAIM_MUTEX:
        return dict(_LOCK)


def publish_state() -> None:
    """把身份/占用写到 discovery 文件，本地其它 Agent 可直接读。"""
    try:
        INSTANCES_DIR.mkdir(parents=True, exist_ok=True)
        payload = {"identity": identity(), "owner": owner(),
                   "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        (INSTANCES_DIR / f"{_port()}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def discover() -> list[dict]:
    """列出本机所有活着的铸想实例（端口 + 谁在用）。"""
    out = []
    if not INSTANCES_DIR.is_dir():
        return out
    for f in sorted(INSTANCES_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out.append({"port": int(f.stem), **data})
    return out

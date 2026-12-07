# -*- coding: utf-8 -*-
"""从「区域能力注册表」生成 Agent 的 tools / skills / 教程（2026-12-05，M3）。

为什么不手写：手写必然和 UI 漂移。这里注册表是唯一事实源，生成物由 CI 对账
（`python tools/gen_agent_skills.py --check` 不一致就退出码 1）。

产物：
  agent/tools.json             同会话选择工具的 JSON-Schema
  agent/skills/<region>/SKILL.md  每区域一份（agentskills 格式）
  agent/tutorials/<action>.md  分步教程（含前置菜单与验证方式）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agent_ui import actions as _actions  # noqa: F401  注册动作
from backend.agent_ui.dispatch import public_actions as list_actions
from backend.agent_ui.registry import REGIONS
from backend.agent_ui.choices import _CHOICE_OF

OUT = ROOT / "agent"

# Remove only exact, known generated placeholders; preserve edited user files.
OBSOLETE_GENERATED = {
    'tutorials/chat-set_requirement.md': 'e67618eeb09c5c83f40ec43f1f713e328dc083a0e76c35618ae15cc8541369a8',
    'tutorials/settings-set_model.md': '20c67d8f8ceabf94f0b437e614e5610b83411a81463c55a1d17fd76a8ba4b6fa',
    'tutorials/actions-generate_image.md': '37b9ad5427b0aea06613df528d7cb7f1bae1df66f54cb5d867af78cc07917ccd',
    'tutorials/actions-build_3d.md': '80205e5870ff4bcd3eeca7fe54ef785fea74e84d01a96a27f7b53fe5d154686a',
    'tutorials/actions-export_stl.md': '6161b13a61901710e509f77fb5265c2bd025239658aff15059b52c5ad33e3d26',
    'tutorials/menu-close.md': '8324855d494607e22b7013a21a18f131c51bf0161f723d917547098ee310e280',
    'tutorials/chat-send.md': '01bd263d656bcfc6dba215dcfcfe26843d1df248244f1728524a5844ec5c25b7',
    'tutorials/library-upload.md': 'afff3a49fcd6b9752960b3f34f5801a483a2b3c43da0c57f0fe1f8979f06b54b',
    'skills/actions/SKILL.md': '070e4e89c8aba52c47b09a6ce6010a5b03648ff5808ecba59dd3b1afbc389075',
}


def _obsolete_generated_files():
    for rel, expected in OBSOLETE_GENERATED.items():
        path = OUT / rel
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            yield rel


def tools_payload() -> dict:
    tools = [{
        "name": "forgeform_choose",
        "action": "choose",
        "label": "选一个选项",
        "region": "chat",
        "description": "先选择活动会话和作品，读取当前可选项，再选择其中已启用的选项。"
                       "只能选屏幕上真实可见的项，不允许自由发挥。",
        "parameters": {"type": "object",
                       "properties": {"choice": {"type": "string", "description": "choices 返回的 id"},
                                      "payload": {"type": "object", "description": "选项需要的参数"},
                                      "session_id": {"type": "string"},
                                      "project_id": {"type": "string"}},
                       "required": ["choice", "session_id", "project_id"]},
        "ui": {"elem_id": "", "highlight": True},
    }]
    return {"schema_version": 1, "generated_from": "backend/agent_ui/registry.py",
            "protocol": {"mode": "choice",
                         "list": "/agent/choices",
                         "do": "/agent/choose",
                         "state": "/agent/state",
                         "human_actions": "/agent/activity?actor=human"},
            "endpoint": {"sessions": "/agent/sessions", "state": "/agent/state", "choices": "/agent/choices",
                         "choose": "/agent/choose", "command_status": "/agent/commands/{id}",
                         "activity": "/agent/activity"},
            "tools": tools}


def skill_markdown(region_id: str) -> str:
    region = REGIONS[region_id]
    acts = [a for a in list_actions().values() if a.region == region_id]
    if not acts:
        return ""
    rows_list = []
    for a in acts:
        if a.requires_open:
            hint = '先选择展开菜单：' + a.requires_open[0]
        else:
            hint = "\u2014"
        choice = _CHOICE_OF.get(a.id, ("未接入",))[0]
        rows_list.append("| `" + choice + "` | " + a.label + " | "
                         + (", ".join(s.name for s in a.args) or "\u2014") + " | " + hint + " |")
    rows = "\n".join(rows_list)
    return f"""---
name: forgeform-{region_id}
description: 铸想 ForgeForm 的「{region.label}」区域能力：{", ".join(a.label for a in acts)}。
  当需要{region.label}相关操作时使用；只允许调用本区域列出的动作，不能跨级。
---

# {region.label}（{region_id}）

## 何时使用
用户要{region.label}相关的操作（{", ".join(a.label for a in acts)}）时。

## 先看状态
```
GET /agent/sessions
GET /agent/choices?session_id=<会话>&project_id=<作品>
```
- 以当前实例返回的选项和可用状态为准；没有可用回执时不要执行。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
{rows}

## 调用
```
POST /agent/choose
{{"session_id": "<会话>", "project_id": "<作品>", "choice": "<当前可用选项 id>", "payload": {{...}}}}
```
返回排队状态和命令编号时，通过 `GET /agent/commands/<编号>` 等待实际完成；排队不代表成功。
选项未启用时读取其 `reason`，先完成界面前置步骤；尚未接入的操作不要调用。

## 验证
- 查询命令状态，确认显示完成或失败；再读取界面状态核对结果。
- 通过 `GET /agent/activity` 查看记录；界面活动区显示 Agent 的操作。
"""


def tutorial_markdown(action_id: str) -> str:
    a = list_actions()[action_id]
    steps = []
    n = 1
    for need in a.requires_open:
        steps.append(f"{n}. 从当前选项选择展开菜单 {need}，等待界面确认。")
        n += 1
    arg_hint = ""
    if a.args:
        arg_hint = "，" + "，".join(
            f"`{s.name}`={'/'.join(s.choices) if s.choices else s.type}" for s in a.args)
    choice = _CHOICE_OF.get(action_id, ("未接入",))[0]
    steps.append(f"{n}. 读取当前选项，若 `{choice}` 可用则选择它{arg_hint}。")
    n += 1
    steps.append(f"{n}. 若返回命令编号，查询 `/agent/commands/<编号>`，等待界面确认完成或失败。")
    n += 1
    steps.append(f"{n}. 复核：`GET /agent/state` 确认 `project.phase` 与 `data` 已更新")
    return f"""# 教程：{a.label}

> 动作 id：`{action_id}`　区域：`{a.region}`　按钮：`{a.elem_id}`

## 前置检查
```
GET /agent/sessions
GET /agent/state?session_id=<会话>&project_id=<作品>
```
读取 `/agent/choices`，确认目标选项当前可用。

## 步骤
{chr(10).join(steps)}

## 失败怎么排查
| 返回 | 含义 | 处理 |
|---|---|---|
| 选项不可用 | 按钮未显示、前置步骤未完成或尚未接入 | 查看选项的 `reason` |
| 命令失败或超时 | 界面没有确认操作 | 查看活动记录和命令状态后重试 |
"""


def build() -> dict[str, str]:
    files: dict[str, str] = {"tools.json": json.dumps(tools_payload(), ensure_ascii=False, indent=2) + "\n"}
    for region_id in REGIONS:
        md = skill_markdown(region_id)
        if md:
            files[f"skills/{region_id}/SKILL.md"] = md
    for action_id in list_actions():
        files[f"tutorials/{action_id.replace('.', '-')}.md"] = tutorial_markdown(action_id)
    return files


def write_all(force: bool = True) -> list[str]:
    written = []
    for rel, content in build().items():
        path = OUT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if force or not path.exists() or path.read_text(encoding="utf-8") != content:
            path.write_text(content, encoding="utf-8")
            written.append(rel)
    for rel in _obsolete_generated_files():
        (OUT / rel).unlink()
    return written


def check() -> list[str]:
    """返回与磁盘不一致的文件（CI 用）。"""
    drift = []
    for rel, content in build().items():
        path = OUT / rel
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            drift.append(rel)
    drift.extend(_obsolete_generated_files())
    return drift


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate agent tools/skills/tutorials from the registry")
    ap.add_argument("--check", action="store_true", help="only verify; exit 1 if out of date")
    args = ap.parse_args(argv)
    if args.check:
        drift = check()
        if drift:
            print("generated files out of date:\n  " + "\n  ".join(drift))
            print("run: python tools/gen_agent_skills.py")
            return 1
        print(f"OK: {len(build())} generated files match the registry")
        return 0
    written = write_all()
    print(f"wrote {len(written)} file(s) under {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

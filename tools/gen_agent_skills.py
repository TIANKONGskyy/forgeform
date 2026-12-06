# -*- coding: utf-8 -*-
"""从「区域能力注册表」生成 Agent 的 tools / skills / 教程（2026-12-05，M3）。

为什么不手写：手写必然和 UI 漂移。这里注册表是唯一事实源，生成物由 CI 对账
（`python tools/gen_agent_skills.py --check` 不一致就退出码 1）。

产物：
  agent/tools.json             每个动作一个 JSON-Schema 工具
  agent/skills/<region>/SKILL.md  每区域一份（agentskills 格式）
  agent/tutorials/<action>.md  分步教程（含前置菜单与验证方式）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agent_ui import actions as _actions  # noqa: F401  注册动作
from backend.agent_ui.dispatch import actions as list_actions
from backend.agent_ui.registry import REGIONS

OUT = ROOT / "agent"


def _type_map(spec_type: str) -> str:
    return {"int": "integer", "float": "number", "bool": "boolean"}.get(spec_type, "string")


def tools_payload() -> dict:
    tools = []
    for a in list_actions().values():
        props = {}
        required = []
        for spec in a.args:
            item = {"type": _type_map(spec.type), "description": spec.name}
            if spec.choices:
                item["enum"] = list(spec.choices)
            props[spec.name] = item
            if spec.required:
                required.append(spec.name)
        tools.append({
            "name": a.id.replace(".", "__"),
            "action": a.id,
            "label": a.label,
            "region": a.region,
            "description": f"{a.label}（区域：{a.region}{'，需先展开 ' + '、'.join(a.requires_open) if a.requires_open else ''}）",
            "parameters": {"type": "object", "properties": props, "required": required},
            "ui": {"elem_id": a.elem_id, "highlight": True},
        })
    tools.insert(0, {
        "name": "forgeform_choose",
        "action": "choose",
        "label": "选一个选项",
        "region": "chat",
        "description": "先 GET /agent/choices 拿当前可选项，再 POST /agent/choose {choice, payload}。"
                       "只能选屏幕上真实可见的项，不允许自由发挥。",
        "parameters": {"type": "object",
                       "properties": {"choice": {"type": "string", "description": "choices 返回的 id"},
                                      "payload": {"type": "object", "description": "选项需要的参数"}},
                       "required": ["choice"]},
        "ui": {"elem_id": "", "highlight": True},
    })
    return {"schema_version": 1, "generated_from": "backend/agent_ui/registry.py",
            "protocol": {"mode": "choice",
                         "list": "/agent/choices",
                         "do": "/agent/choose",
                         "state": "/agent/state",
                         "human_actions": "/agent/activity?actor=human"},
            "endpoint": {"state": "/agent/state", "act": "/agent/act",
                         "menu": "/agent/menu", "events": "/agent/events",
                         "tutorial": "/agent/tutorial"},
            "tools": tools}


def skill_markdown(region_id: str) -> str:
    region = REGIONS[region_id]
    acts = [a for a in list_actions().values() if a.region == region_id]
    if not acts:
        return ""
    rows_list = []
    for a in acts:
        if a.requires_open:
            hint = '需先 POST /agent/menu {"region": "' + a.requires_open[0] + '", "open": true}'
        else:
            hint = "\u2014"
        rows_list.append("| `" + a.id + "` | " + a.label + " | "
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
GET /agent/state
```
- `project.phase` 决定哪些按钮可见；`regions.{region_id}` 给出本区域动作与 `visible`。
- 只有 `visible: true` 的动作才能调；否则会 403。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
{rows}

## 调用
```
POST /agent/act
{{"action": "<动作 id>", "args": {{...}}}}
```
成功返回 `{{"ok": true, "result": {{"output": ...}}}}`；
`409 menu_closed` → 先 `POST /agent/menu {{"region": "{region_id}", "open": true}}` 再重试；
`403` → 当前阶段这个按钮不可用，先完成前置步骤（看 `project.phase`）。

## 验证
- 动作返回的 `output` 里有产物路径（`selected` / `glb` / `stl`）；
- 界面会高亮对应按钮（`elem_id`），人能看到 Agent 在做什么；
- 每次调用写入 `logs/agent-ops.jsonl`，可用 `GET /agent/events` 实时看。
"""


def tutorial_markdown(action_id: str) -> str:
    a = list_actions()[action_id]
    steps = []
    n = 1
    for need in a.requires_open:
        steps.append(f"{n}. 展开菜单：`POST /agent/menu {{\"region\": \"{need}\", \"open\": true}}`"
                     f"（界面上对应区域会展开/高亮）")
        n += 1
    arg_hint = ""
    if a.args:
        arg_hint = "，" + "，".join(
            f"`{s.name}`={'/'.join(s.choices) if s.choices else s.type}" for s in a.args)
    steps.append(f"{n}. 执行：`POST /agent/act {{\"action\": \"{action_id}\", \"args\": {{...}}}}`{arg_hint}")
    n += 1
    steps.append(f"{n}. 看结果：返回的 `output` 里找产物路径；界面上按钮 `{a.elem_id}` 会高亮，"
                 f"顶部浮层显示「{a.label}」进度")
    n += 1
    steps.append(f"{n}. 复核：`GET /agent/state` 确认 `project.phase` 与 `data` 已更新")
    return f"""# 教程：{a.label}

> 动作 id：`{action_id}`　区域：`{a.region}`　按钮：`{a.elem_id}`

## 前置检查
```
GET /agent/state
```
确认 `regions.{a.region}` 里这个动作 `visible: true`（不同 phase 按钮可见性不同）。

## 步骤
{chr(10).join(steps)}

## 失败怎么排查
| 返回 | 含义 | 处理 |
|---|---|---|
| 404 | 动作不在注册表 | 只能调 `/agent/state` 列出的动作 |
| 409 menu_closed | 二级菜单没展开 | 先 `POST /agent/menu` |
| 422 | 参数不合 schema | 按 `agent/tools.json` 的类型/枚举改 |
| 403 | 当前阶段按钮不可见 | 先完成前置步骤（看 phase） |
| 500 | 执行出错 | 看 `logs/agent-ops.jsonl` 的 error 字段 |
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
    return written


def check() -> list[str]:
    """返回与磁盘不一致的文件（CI 用）。"""
    drift = []
    for rel, content in build().items():
        path = OUT / rel
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            drift.append(rel)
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

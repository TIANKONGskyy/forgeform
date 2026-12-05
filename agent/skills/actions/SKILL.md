---
name: forgeform-actions
description: 铸想 ForgeForm 的「动作区」区域能力：生成图片, 生成 3D, 导出 STL。
  当需要动作区相关操作时使用；只允许调用本区域列出的动作，不能跨级。
---

# 动作区（actions）

## 何时使用
用户要动作区相关的操作（生成图片, 生成 3D, 导出 STL）时。

## 先看状态
```
GET /agent/state
```
- `project.phase` 决定哪些按钮可见；`regions.actions` 给出本区域动作与 `visible`。
- 只有 `visible: true` 的动作才能调；否则会 403。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
| `actions.generate_image` | 生成图片 | — | — |
| `actions.build_3d` | 生成 3D | — | — |
| `actions.export_stl` | 导出 STL | — | — |

## 调用
```
POST /agent/act
{"action": "<动作 id>", "args": {...}}
```
成功返回 `{"ok": true, "result": {"output": ...}}`；
`409 menu_closed` → 先 `POST /agent/menu {"region": "actions", "open": true}` 再重试；
`403` → 当前阶段这个按钮不可用，先完成前置步骤（看 `project.phase`）。

## 验证
- 动作返回的 `output` 里有产物路径（`selected` / `glb` / `stl`）；
- 界面会高亮对应按钮（`elem_id`），人能看到 Agent 在做什么；
- 每次调用写入 `logs/agent-ops.jsonl`，可用 `GET /agent/events` 实时看。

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
GET /agent/choices
```
- 以当前实例返回的选项和可用状态为准；没有可用回执时不要执行。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
| `gen_image` | 生成图片 | — | — |
| `build_3d` | 生成 3D | — | — |
| `export_stl` | 导出 STL | — | — |

## 调用
```
POST /agent/choose
{"choice": "<当前可用选项 id>", "payload": {...}}
```
成功返回 `{"ok": true, "result": {"output": ...}}`；
`409 menu_closed` → 先选择并确认展开相应菜单，再读取选项；
`403` → 当前阶段这个按钮不可用，先完成前置步骤（看 `project.phase`）。

## 验证
- 动作返回的 `output` 里有产物路径（`selected` / `glb` / `stl`）；
- 界面会高亮对应按钮（`elem_id`），人能看到 Agent 在做什么；
- 每次调用写入 `logs/agent-ops.jsonl`，可用 `GET /agent/events` 实时看。

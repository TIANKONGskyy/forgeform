---
name: forgeform-library
description: 铸想 ForgeForm 的「作品库」区域能力：列出作品库, 选中候选图, 上传参考图。
  当需要作品库相关操作时使用；只允许调用本区域列出的动作，不能跨级。
---

# 作品库（library）

## 何时使用
用户要作品库相关的操作（列出作品库, 选中候选图, 上传参考图）时。

## 先看状态
```
GET /agent/choices
```
- 以当前实例返回的选项和可用状态为准；没有可用回执时不要执行。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
| `library` | 列出作品库 | — | 先选择展开菜单：library |
| `pick_image` | 选中候选图 | path | 先选择展开菜单：library |
| `upload_image` | 上传参考图 | name, content_b64 | 先选择展开菜单：library |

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

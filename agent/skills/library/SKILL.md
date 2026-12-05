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
GET /agent/state
```
- `project.phase` 决定哪些按钮可见；`regions.library` 给出本区域动作与 `visible`。
- 只有 `visible: true` 的动作才能调；否则会 403。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
| `library.list` | 列出作品库 | — | 需先 POST /agent/menu {"region": "library", "open": true} |
| `library.select` | 选中候选图 | path | 需先 POST /agent/menu {"region": "library", "open": true} |
| `library.upload` | 上传参考图 | name, content_b64 | 需先 POST /agent/menu {"region": "library", "open": true} |

## 调用
```
POST /agent/act
{"action": "<动作 id>", "args": {...}}
```
成功返回 `{"ok": true, "result": {"output": ...}}`；
`409 menu_closed` → 先 `POST /agent/menu {"region": "library", "open": true}` 再重试；
`403` → 当前阶段这个按钮不可用，先完成前置步骤（看 `project.phase`）。

## 验证
- 动作返回的 `output` 里有产物路径（`selected` / `glb` / `stl`）；
- 界面会高亮对应按钮（`elem_id`），人能看到 Agent 在做什么；
- 每次调用写入 `logs/agent-ops.jsonl`，可用 `GET /agent/events` 实时看。

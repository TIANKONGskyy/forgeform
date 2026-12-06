---
name: forgeform-chat
description: 铸想 ForgeForm 的「创作对话」区域能力：提交需求, 展开菜单, 收起菜单, 发送消息, 新建对话。
  当需要创作对话相关操作时使用；只允许调用本区域列出的动作，不能跨级。
---

# 创作对话（chat）

## 何时使用
用户要创作对话相关的操作（提交需求, 展开菜单, 收起菜单, 发送消息, 新建对话）时。

## 先看状态
```
GET /agent/state
```
- `project.phase` 决定哪些按钮可见；`regions.chat` 给出本区域动作与 `visible`。
- 只有 `visible: true` 的动作才能调；否则会 403。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
| `chat.set_requirement` | 提交需求 | text | — |
| `menu.open` | 展开菜单 | region | — |
| `menu.close` | 收起菜单 | region | — |
| `chat.send` | 发送消息 | text | — |
| `chat.new` | 新建对话 | — | — |

## 调用
```
POST /agent/act
{"action": "<动作 id>", "args": {...}}
```
成功返回 `{"ok": true, "result": {"output": ...}}`；
`409 menu_closed` → 先 `POST /agent/menu {"region": "chat", "open": true}` 再重试；
`403` → 当前阶段这个按钮不可用，先完成前置步骤（看 `project.phase`）。

## 验证
- 动作返回的 `output` 里有产物路径（`selected` / `glb` / `stl`）；
- 界面会高亮对应按钮（`elem_id`），人能看到 Agent 在做什么；
- 每次调用写入 `logs/agent-ops.jsonl`，可用 `GET /agent/events` 实时看。

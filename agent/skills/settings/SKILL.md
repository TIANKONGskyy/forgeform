---
name: forgeform-settings
description: 铸想 ForgeForm 的「画质与模型」区域能力：设置画质, 设置出图/建模模型。
  当需要画质与模型相关操作时使用；只允许调用本区域列出的动作，不能跨级。
---

# 画质与模型（settings）

## 何时使用
用户要画质与模型相关的操作（设置画质, 设置出图/建模模型）时。

## 先看状态
```
GET /agent/sessions
GET /agent/choices?session_id=<会话>&project_id=<作品>
```
- 以当前实例返回的选项和可用状态为准；没有可用回执时不要执行。

## 动作
| 动作 | 界面按钮 | 参数 | 前置 |
|---|---|---|---|
| `quality` | 设置画质 | quality | — |
| `model` | 设置出图/建模模型 | kind, key | — |

## 调用
```
POST /agent/choose
{"session_id": "<会话>", "project_id": "<作品>", "choice": "<当前可用选项 id>", "payload": {...}}
```
返回排队状态和命令编号时，通过 `GET /agent/commands/<编号>` 等待实际完成；排队不代表成功。
选项未启用时读取其 `reason`，先完成界面前置步骤；尚未接入的操作不要调用。

## 验证
- 查询命令状态，确认显示完成或失败；再读取界面状态核对结果。
- 通过 `GET /agent/activity` 查看记录；界面活动区显示 Agent 的操作。

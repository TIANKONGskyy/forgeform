# 教程：收起菜单

> 动作 id：`menu.close`　区域：`chat`　按钮：`menu`

## 前置检查
```
GET /agent/sessions
GET /agent/state?session_id=<会话>&project_id=<作品>
```
读取 `/agent/choices`，确认目标选项当前可用。

## 步骤
1. 读取当前选项，若 `close_menu` 可用则选择它，`region`=chat/actions/settings/viewer/library/install。
2. 若返回命令编号，查询 `/agent/commands/<编号>`，等待界面确认完成或失败。
3. 复核：`GET /agent/state` 确认 `project.phase` 与 `data` 已更新

## 失败怎么排查
| 返回 | 含义 | 处理 |
|---|---|---|
| 选项不可用 | 按钮未显示、前置步骤未完成或尚未接入 | 查看选项的 `reason` |
| 命令失败或超时 | 界面没有确认操作 | 查看活动记录和命令状态后重试 |

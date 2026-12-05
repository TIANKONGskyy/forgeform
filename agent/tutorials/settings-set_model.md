# 教程：设置出图/建模模型

> 动作 id：`settings.set_model`　区域：`settings`　按钮：`img_model_dd`

## 前置检查
```
GET /agent/state
```
确认 `regions.settings` 里这个动作 `visible: true`（不同 phase 按钮可见性不同）。

## 步骤
1. 执行：`POST /agent/act {"action": "settings.set_model", "args": {...}}`，`kind`=image/3d，`key`=str
2. 看结果：返回的 `output` 里找产物路径；界面上按钮 `img_model_dd` 会高亮，顶部浮层显示「设置出图/建模模型」进度
3. 复核：`GET /agent/state` 确认 `project.phase` 与 `data` 已更新

## 失败怎么排查
| 返回 | 含义 | 处理 |
|---|---|---|
| 404 | 动作不在注册表 | 只能调 `/agent/state` 列出的动作 |
| 409 menu_closed | 二级菜单没展开 | 先 `POST /agent/menu` |
| 422 | 参数不合 schema | 按 `agent/tools.json` 的类型/枚举改 |
| 403 | 当前阶段按钮不可见 | 先完成前置步骤（看 phase） |
| 500 | 执行出错 | 看 `logs/agent-ops.jsonl` 的 error 字段 |

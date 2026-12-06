# 教程：设置出图/建模模型

> 动作 id：`settings.set_model`　区域：`settings`　按钮：`img_model_dd`

## 前置检查
```
GET /agent/state
```
读取 `/agent/choices`，确认目标选项当前可用。

## 步骤
1. 读取当前选项，若 `model` 可用则选择它，`kind`=image/3d，`key`=str。
2. 看结果：返回的 `output` 里找产物路径；界面上按钮 `img_model_dd` 会高亮，顶部浮层显示「设置出图/建模模型」进度
3. 复核：`GET /agent/state` 确认 `project.phase` 与 `data` 已更新

## 失败怎么排查
| 返回 | 含义 | 处理 |
|---|---|---|
| 404 | 动作不在注册表 | 只能调 `/agent/state` 列出的动作 |
| 409 menu_closed | 二级菜单没展开 | 先选择展开菜单并等待确认 |
| 422 | 参数不合 schema | 按 `agent/tools.json` 的类型/枚举改 |
| 403 | 当前阶段按钮不可见 | 先完成前置步骤（看 phase） |
| 500 | 执行出错 | 看 `logs/agent-ops.jsonl` 的 error 字段 |

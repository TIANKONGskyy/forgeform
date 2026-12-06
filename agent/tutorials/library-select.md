# 教程：选中候选图

> 动作 id：`library.select`　区域：`library`　按钮：`asset_pick`

## 前置检查
```
GET /agent/state
```
读取 `/agent/choices`，确认目标选项当前可用。

## 步骤
1. 从当前选项选择展开菜单 library，等待界面确认。
2. 读取当前选项，若 `pick_image` 可用则选择它，`path`=str。
3. 看结果：返回的 `output` 里找产物路径；界面上按钮 `asset_pick` 会高亮，顶部浮层显示「选中候选图」进度
4. 复核：`GET /agent/state` 确认 `project.phase` 与 `data` 已更新

## 失败怎么排查
| 返回 | 含义 | 处理 |
|---|---|---|
| 404 | 动作不在注册表 | 只能调 `/agent/state` 列出的动作 |
| 409 menu_closed | 二级菜单没展开 | 先选择展开菜单并等待确认 |
| 422 | 参数不合 schema | 按 `agent/tools.json` 的类型/枚举改 |
| 403 | 当前阶段按钮不可见 | 先完成前置步骤（看 phase） |
| 500 | 执行出错 | 看 `logs/agent-ops.jsonl` 的 error 字段 |

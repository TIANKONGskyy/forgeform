# 改模 · 版本（P0-6：P0-A 的 ops 接进旧创作空间）

> 2026-12-18，v5.27.0。位置：旧「创作空间」→ 右侧 **改模 · 版本** 折叠（不换 UI、不启 7870 套件）。
> 复用 P0-A `backend/suite/ops.py`（尺寸/切底/减面/材质/贴图/改名 + 指标），版本存 `projects/<folder>/revisions/`。

## 用法

1. 旧 7860，先有当前模型（生成 3D 后）→ 展开右侧 **改模 · 版本**。
2. 选操作、填参数（首次「应用改模」会自动以当前模型建 `v001` 基线）：
   - 改尺寸：高度 mm（`60` / `8cm`；等比缩放，底面落地居中）
   - 切底：`auto`（自动探测底座，探测不到回退 6mm）或毫米数（`5` / `6mm`）
   - 减面：目标面数（`20000`）或比例（`50%` / `0.5`）
   - 颜色/材质：`#d93a2f 0.2 0.8`（颜色 [金属度] [粗糙度]；也支持「红色」）
   - 贴图：上传参考图（正面投影 + UV 烘焙，xatlas）
   - 改名：新名字（只改版本标题，不重算几何）
3. 点 **应用改模** → 生成 `v002…`；当前模型、查看器、STL/下载、候选联动更新；模型同时登记进「我的资产」（类型：精修）。
4. 版本：下拉选版本 → **回退到所选版本**；或 **回退上一版**（按版本 parent 回退，即撤销上一次改模）；
   **刷新版本** 在模型被外部重新生成后重建基线（旧 `revisions` 保留为 `revisions_prev/`）。
5. 当前项目 `model.glb` / `model.stl` 同步为 active 版本（`pm.save_project`），旧按钮/导出/拆件/打印检查直接用改后模型。

## 实测（2026-12-18）

- 单测 `tests/test_model_edit.py` **5 passed**：基线、尺寸 60mm、材质（颜色/金属/粗糙）、减面 ≤200 面、改名、版本列表、回退 v001、8cm→80mm、parent 回退、切底 5mm/auto、非法参数、外部新模型重置基线、贴图真机（P0-A 投影+UV）、handler 17 输出（apply/undo/refresh/rollback）。
- 真浏览器（开发 7875，Edge/CDP，robot 79,922 面 / 46.9×25.2×80mm）：
  - 应用「高度 60」→ **v002**（或复用已有版本时 v003）：`[46.93,25.16,80.0] → [35.2,18.87,60.0] mm`，均水密；查看器/对话/状态/版本下拉同步；`110-model-edit-apply.png`。
  - 回退上一版 → **v001**（79,922 面 / 80mm），状态显示 `已回退到 v001`；`111-model-edit-undo.png`。
  - 版本索引 `112-model-edit-versions.json`（3 版，含 parent/op/metrics）。
- 备注：E2E 暴露并修正了「只读版本列表误触发建基线」；现 `version_choices(ensure=False)` 只读，应用/刷新才建基线。

## 实现

- `backend/model_edit.py`：`OPS`、`ensure_baseline()`、`apply()`、`restore(previous=)`、`version_choices()`、`status_text()`；
  版本目录与 P0-A 一致（`model.stl/model.glb/meta.json`），直接调 `suite.ops.apply_op`；`revisions_prev` 保留旧系列。
- `app.py`：`on_model_edit_apply/rollback/undo/refresh`；输出 17 项（state + 14 UI + 版本下拉 + 状态）；改模后登记资产、`pm.save_project`。
- `ui/layout.py`：侧栏「改模 · 版本」折叠（操作/参数/贴图/版本/回退/状态）；沿用 `template-panel` 深色变量（无紫）。
- 未新增 7870 依赖；旧 UI 其它折叠与能力不变。

## 边界（如实）

- 改模作用于当前模型；外部重新生成 3D 后基线会自动重置（旧版挪到 `revisions_prev/`，只保留一份旧系列）。
- 贴图是 P0-A 的正面投影 + UV 烘焙（单图、xatlas），不是多视角 PBR；PBR 贴图仍走「更多工具→贴图 PBR」。
- 切底 `auto` 依赖底座平面探测；无平底时回退 6mm（可在报告/状态看）。
- 改名只改版本/资产标题，不改旧项目文件夹名（避免动对话/路径）。
- 版本不跨项目共享；P0-A 套件（7870）独立数据仍在，二者同 ops 不同存储。
- 对比 UI 未做；模板结果的版本回退即用本入口（先 3D 后改模）。

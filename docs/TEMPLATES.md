# 模板 · 一键同款（P0-3）

> 2026-12-18，v5.26.0。位置：旧「创作空间」→ 右侧 **模板 · 一键同款** 折叠面板（不换 UI、不新增页面）。
> 参考 ComfyUI「模板即 JSON + 少量可懂参数」与国内商业化软件（即梦/可灵/美图/稿定）的「模板 / 同款」。

## 六个模板（v1；v5.30.0 增「表情包套图」）

| 模板 | 输入 | 做什么 | 引擎 | 实测/预计 |
|---|---|---|---|---|
| 🧍 **手办化** | 参考图（上传或当前选中图） | 参考图 → 3D 手办（本机 Hunyuan3D Mini） | `figure3d` | **真机 294.1s（4m54s；mesh 259.5s + STL 34s）**；GLB 31.2MB、STL 9.5MB/199,998 面 |
| 🖼 **抠图换背景** | 参考图 | BiRefNet 抠图 + 浅色背景（CPU 合成）→ 自动设为当前参考图，可继续生成 3D | `cutout_bg` | **7.9s**（抠图 3.1s） |
| 😀 **透明贴纸 / 表情包** | 参考图 | 抠图 + 白色描边 → 透明底 PNG（可当贴纸/表情包） | `sticker` | **9.7s**（两段抠图；透明底 903×915、白描边 14px） |
| 🎁 **表情包套图** | 参考图 + 文字（提示词栏逗号分隔） | 6 张透明 PNG + 6 个弹跳 GIF + 拼图 + ZIP；进资产（表情包） | `sticker_pack` | **10.2s**（对话实测；6 PNG/6 GIF/ZIP 3.2MB） |
| 📦 **产品图** | 提示词（预填可改） | 一句话 → 棚拍产品图（仅出图，不建模；结果 3 张候选） | `image3d`→仅 image | **30.4s** / 3 张候选 / 512² |
| 🗿 **3D 摆件** | 提示词（预填可改） | 描述 → 先出图 → 自动选第一张 → 3D 摆件 | `image3d` | 约 2–5 分钟（出图 + 3D） |

- 结果进当前作品：候选图（`candidates/tpl_*` 或 `cand_*.png`）、对话（用户「（模板：xxx）」+ 助手结果）、「我的资产」（图片 `template:*` 来源；3D 由现有 3D 流程登记）。
- 一键同款后可直接用旧按钮继续：生成 3D / 导出 STL / 拆件 / 打印检查 / 图片工坊。
- 模板面板样式压回旧墨绿（图片上传/工具条不露 Gradio 紫）；旧侧栏其它折叠不变。

## 实现

- `backend/templates.py`：5 模板注册表（`id/icon/name/desc/requires/engine/prompt/eta`）、`choices()`、`get()`、`default_prompt()`、`markdown()`。
- `backend/image_workshop.py`：新增 `make_sticker()`（抠图 + MaxFilter 描边 + 透明底裁切）。
- `app.py`：`on_template_pick()`（切模板更新说明/默认提示词）、`on_template_run()`（五引擎编排；输出 16 项：state + 14 UI + 模板状态）；
  事件 `tpl_pick.change` / `tpl_run.click`（concurrency_limit=1）；结果后刷新资产。
- `ui/layout.py`：侧栏「模板 · 一键同款」折叠（模板下拉、说明、参考图、提示词、一键同款、状态）；`ui/image_workshop.css` 模板面板配色。
- `tests/test_templates.py`：6 条（注册表/切换、透明贴纸描边、快模板 handler、3D 摆件编排与自动选图、手办化编排）。
- 表情包套图另见 `docs/STICKER-PACK.md`、`tests/test_sticker_pack.py`（PNG/GIF/拼图/ZIP/对话入口）。

## 实测证据（2026-12-18）

- `probe_fast.py`（真机 ComfyUI）：抠图换背景 7.9s、透明贴纸 9.7s（输出 16 项 / 候选 / 参考图）；截图 `p0a-shots/100-template-sticker.png`、`101-template-cutout-bg.png`。
- `probe_product.py`（真机出图）：产品图 30.4s、3 张候选、512²；`102-template-product.png`。
- 真浏览器（开发 7875，Edge/CDP）：打开「模板 · 一键同款」→ 上传参考图 → 点「一键同款」→ 手办化 3D；
  真机完成 **294.1s**（mesh 259.5s + STL 34s），GLB 31.2MB、STL 9.5MB/199,998 面、preview.png；`103-template-figure-3d.png`。
- 模板面板视觉：旧墨绿/深色（上传顶栏/工具条不露紫）；`104-template-ui.png`。
- 说明：自动选「第一张候选」用于 3D 摆件（模板一键流程）；如想换图，先点候选再生成 3D；产品图保留多候选供挑选。

## 模板 JSON / 高级参数（v5.31.0）

- 模板面板新增 **高级参数 / 模板 JSON** 文本框：切模板自动填入 `{"id","name","engine","prompt","params"}`，可直接改或复制分享；
  「一键同款」会读取其中的 `params`（也接受平铺 params）。
- 可调参数：
  - `border`（贴纸/表情包套图描边 px，2–64；默认 14）
  - `bg_color`（抠图换背景，如 `#123456`）
  - `captions`（表情包套图文字，字符串或数组；优先于提示词框）
  - `candidates`（产品图/3D 摆件候选数 1–9；写到 `state.preview_candidates`）
  - `quality`（手办化/3D 摆件画质：快速/标准/高质量/极致 → `quality_3d`）
  - `model_3d` / `image_model`（覆盖本次模型，需 config 里存在）
- 实测：`{"params":{"bg_color":"#123456"}}` → 换背景输出像素 `(0x12,0x34,0x56)`；`{"params":{"border":20}}` → 状态显示白描边 20px；
  `{"params":{"candidates":4,"quality":"标准"}}` → 3D 摆件 `preview_candidates=4`、`quality_3d=标准`；真浏览器模板面板 JSON 显示正常（`151-template-json-ui.png`）。
- 边界：JSON 非法/参数越界会明确报错（不会静默忽略）；模板 JSON 仅本次生效，不写入模板库（分享靠复制文本）。

## 边界（如实）

- 手办化 = 参考图直接 3D（不经过 2D 重绘）；3D 摆件 = 出图 + 自动选第一张 → 3D；两者都走本机 Hunyuan3D Mini，约数分钟（V100 实测中位约 4 分 15 秒；手办化实测 4m54s，含 1.8M 面后处理与 STL 导出）。
- 模板提示词/参数：已提供模板 JSON 高级参数（v5.31.0）；未做可视化表单/多套模板库。
- 抠图换背景固定浅色 `#f2ede2`；自定义颜色/背景图用「图片工坊」。
- 透明贴纸描边 14px；换色/粗细后续可加参数。
- 对比/版本：模板结果已进候选/「我的资产」；版本回退 + 并排对比已接旧 UI「改模 · 版本」（`docs/MODEL-EDIT.md`）；模板候选对比仍用旧候选图库。
- 模板执行中关闭页面/断线：本机 Gradio 事件可能继续占用显存；等完成或刷新查看结果（与旧流程一致）。

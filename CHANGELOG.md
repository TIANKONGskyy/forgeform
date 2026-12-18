# Changelog

本项目在 2026-11 首次开源，之前的开发没有对外发布版本，所以下面只从首个公开版本开始记。

## v5.32.0 — ComfyUI 工作流 JSON：导出 + 导入运行（P1）

- **入口**：旧「创作空间」→ 更多工具 → 能力工作台 → **⑧ ComfyUI 工作流**（高级；旧 UI 其余不动）。
- **导出**（ComfyUI API 格式 JSON，可拖进 ComfyUI/本页运行）：抠图（BiRefNet，6 节点）、高清放大（RealESRGAN ×4，5 节点）、Z-Image 文生图（10 节点/9 类，可改提示词）。
- **导入运行**：上传 API 格式 JSON（ComfyUI `Save (API Format)`）；若含 `LoadImage` 自动上传输入图并只替换**第一个** LoadImage；提交本机 8188，取回图片输出；输出到 `outputs/workflows/runs/`；当前仅图片输出。
- **实测**：真机导出 cutout/upscale/image 工作流；导入运行 cutout 3.83s、upscale 3.79s（512→2048）；真浏览器 ⑧ 选中并导出 cutout（6 节点、可下载）；截图 `p0a-shots/160-163`。
- **文件**：`backend/comfy_workflow.py`、`backend/capability_ui.py`（⑧ tab）、`tests/test_comfy_workflow.py`、`docs/COMFY-WORKFLOW.md`。
- **2.5D 表情探索（未上线）**：Z-Image masked inpaint 整脸重绘会换人/换发型（denoise 1.0/0.55 实测），不适合同人表情变化；需 52 blendshape/面捕或 LivePortrait 类方案（已记入 roadmap）。
- **边界**：仅 API 格式、仅图片输出、只换第一个 LoadImage、不装缺失节点/模型；只运行信任的本地工作流；长工作流默认 420s 超时。

## v5.31.0 — 模板 JSON 高级参数 + 版本并排对比（P1）

- **模板 JSON / 高级参数**：模板面板新增文本框，切模板自动填 `{id,name,engine,prompt,params}`；可改/复制分享；一键同款读取 params：
  `border`（贴纸/表情包描边 2–64）、`bg_color`、`captions`、`candidates`（1–9）、`quality`（快速/标准/高质量/极致）、`model_3d`/`image_model`；
  非法 JSON/越界明确报错。实测：`bg_color=#123456` → 输出像素 (0x12,0x34,0x56)；`border=20` → 白描边 20px；`candidates=4, quality=标准` → state 生效。
- **版本并排对比**：改模 · 版本下方「对比版本（历史版本）」+「并排对比（所选 vs 当前）」→ 两个小 Model3D + 指标差异（面数/尺寸/水密/材质）；
  改模/回退/刷新后对比下拉自动更新（均为 18 输出）；`on_model_edit_compare`；`model_edit.compare()`。
- **实测**：真浏览器 Edge/CDP（robot）：对话高度 60 → v002；改模面板对比 v001 vs v002 → 两个查看器（80mm/60mm）+ 文本
  `面数 79,922→79,922(+0)`、`尺寸 …→[35.2,18.87,60.0]`、水密 ✓；截图 `150-compare-ui.png`、`151-template-json-ui.png`。
- **文件**：`backend/templates.py`（default_params/to_json）、`backend/model_edit.py`（compare）、`app.py`（`_parse_tpl_params`/模板 JSON、
  `on_model_edit_compare`、18 输出）、`ui/layout.py`（tpl_params、me_cmp/两个 Model3D/对比按钮）、`tests/test_templates.py`、`tests/test_model_edit.py`、
  `docs/TEMPLATES.md`、`docs/MODEL-EDIT.md`。
- **边界**：模板 JSON 仅本次生效（不写模板库/无可视化参数表单）；对比为双小查看器+指标（不是差异高亮/叠加）；候选图对比仍用旧候选图库。

## v5.30.0 — 表情包套图（P1：模板/对话/一键；6 PNG + 6 GIF + 拼图 + ZIP）

- **入口**：模板 · 一键同款 → 新增第 6 个模板 **🎁 表情包套图**；对话 `把当前参考图做成一套表情包`；
  「一键处理当前模型 → 做一套表情包（当前参考图）」（共 14 项）。
- **产物**：`stickers/<时间>/`：6 张 512² 透明 PNG（白描边 14px + 黑字白边文字）、6 个 12 帧弹跳 GIF（白底）、`sheet.png` 拼图、
  `preview_white.png`（设当前参考图，可继续 3D）、`README.txt`、ZIP（约 3.2MB，登记「我的资产」新类型：表情包 😀）。
- **文字**：模板提示词栏填表情文字（逗号/顿号/换行，最多 8 个；留空=收到/好的/谢谢/震惊/无语/加油）。
- **实测**：真机 6 PNG（~199KB/张）+ 6 GIF（~349KB/个）14.1s（抠图 3.13s）；真浏览器对话 **10.19s**（抠图 3.17s；ZIP 3.23MB；资产 `2a9b57af289c`）；
  截图 `p0a-shots/140-143`（拼图/对话/GIF/ZIP）。
- **文件**：`backend/sticker_pack.py`、`backend/templates.py`（第 6 模板）、`app.py`（模板分支 + `_run_sticker_pack_chat`）、
  `backend/capability_router.py`（表情包/贴纸包路由）、`ui/layout.py`、`backend/assets.py`/`asset_ui.py`/`asset_ops.py`（sticker 类型）、
  `tests/test_sticker_pack.py`、`tests/test_templates.py`、`tests/test_edit_route.py`、`docs/STICKER-PACK.md`。
- **边界**：2D 文字表情包（6 张共用同一张图，仅文字不同）；GIF 白底；2.5D/52 blendshape 表情变化 + WebM/WebAR 留 P1 余下；
  视频核查：本机无权重、无云 key（待资源）。

## v5.29.0 — 高清放大（P0-5：RealESRGAN ×4 接入图片工坊/对话/一键）

- **权重**：下载 `RealESRGAN_x4plus.pth`（64MB，hf-mirror）到 `D:\ComfyUI-New\models\upscale_models\`；ComfyUI 原生节点
  `UpscaleModelLoader → ImageUpscaleWithModel`，不重绘、不改内容。
- **入口**：图片工坊模式 **高清放大（×4）**；对话 `把当前参考图高清放大` / `放大到 2K` / `放大到 4K`；
  「一键处理当前模型 → 高清放大（当前参考图）」（共 13 项）。输出 `candidates/shop_up_*` / `chat_up_*`，自动设为当前参考图，可继续 3D。
- **实测**：512×512 → 2048×2048 **4.17s**（对话路径 **3.84s**，3.6MB PNG）；`max_side` 默认 2048（对话 4K=4096），超限 LANCZOS 回缩；
  截图 `p0a-shots/130-132`；真浏览器 Edge/CDP 对话放大通过。
- **文件**：`backend/image_workshop.py`（`build_upscale_workflow`/`upscale`/availability）、`app.py`（图片工坊 upscale 分支、对话分流）、
  `backend/capability_router.py`（高清/超分/图片放大；几何「放大」仍走改模）、`ui/layout.py`（模式 + 一键选项）、
  `tests/test_image_workshop.py`、`tests/test_edit_route.py`、`docs/IMAGE-WORKSHOP.md`、`docs/CHAT-ACTIONS.md`。
- **边界**：RealESRGAN 只放大/平滑，不补内容；face restore 模型仍缺（P1）；UI 模式固定 2048，对话 4K 可到 4096；显存未单测峰值。
- **P0 状态**：P0-1 图片工坊、P0-2 拆件/3MF、P0-3 模板、P0-4 对话/一键、P0-6 改模/版本、P0-5 高清放大均已落地；face restore/视频等留 P1。

## v5.28.0 — 对话/一键入口收口（P0-4：改模、抠图、换背景直通）

- **对话直通**（旧 7860，无需切面板）：
  - 改模：`把高度改成 60 毫米`、`高度改成 8cm`、`切掉底座`、`切掉底部 8 毫米`、`减面到 2 万`、`面数减半`、`改成红色，哑光`、`改名为夜灯`；
    多步可连写（同一次生成 v002/v003）；复用 P0-A `suite.agent.parse_instruction` + 新 `model_edit.apply(params=)`；结果进版本/查看器/STL/资产。
  - 图片：`把当前参考图抠图`、`给当前参考图换蓝色背景`、`换个背景 #1f6f78`；基于当前参考图，产出 `candidates/chat_cut_*` / `chat_bg_*`，
    自动设为当前参考图，可继续生成 3D。
- **一键处理当前模型** 新增 5 项（共 12 项）：抠图（当前参考图）、换浅色背景、切掉底座、减面到 2 万、高度改成 120mm。
- **不做进对话的**（有原因）：局部重绘/消除（需涂抹遮罩）、贴图投影（需上传图）、模板同款（模板按钮）、拆件细调（面板/CLI）、高清/视频（无权重）。
- **实测**：真浏览器 Edge/CDP（robot 79,922 面 + 参考图）：高度 60 → 1.0s v002（[35.2,18.87,60.0]mm）；
  减面到 2 万 → 0.4s v003（79,922→20,000 面）；抠图 → 3.11s；换蓝色背景 → 3.14s（#2f6fd9）；截图 `p0a-shots/120-122`。
- **文件**：`backend/capability_router.py`、`app.py`（`_run_image_edit_chat` + `_run_capability` 分流）、`ui/handlers_capability.py`（model_edit）、
  `ui/layout.py`（5 个新选项）、`backend/model_edit.py`（`params=` 直传）、`tests/test_edit_route.py`、`docs/CHAT-ACTIONS.md`。
- **修正**：`describe_ops` 返回字符串被逐字 join → 提示乱码；现直接使用 + 断言。
- **边界**：对话换背景只做纯色（#hex/白黑红蓝绿灰米浅暖）；上传背景/自定义色用图片工坊；对话抠图/换背景后 `phase=selecting`；模型仍保留。

## v5.27.0 — 改模 · 版本（P0-6：P0-A 改模/回退接旧创作空间）

- **位置**：旧「创作空间」→ 右侧 **改模 · 版本** 折叠（旧墨绿；不换 UI、不启 7870）。
  复用 P0-A `suite.ops`：改尺寸（高度 mm/cm）、切底（auto/mm）、减面（面数/比例）、颜色/材质（#hex/颜色名 + 金属/粗糙）、
  贴图（参考图投影+UV）、改名；首次应用自动建 v001 基线，每次改模一版；`回退到所选版本` / `回退上一版`（按 parent 撤销）/ `刷新版本`。
- **联动**：改后 `state.glb_path/stl_path` 指向 active 版本并 `pm.save_project` → 查看器、STL 下载、对话、拆件/打印检查全用新模型；
  新增模型登记进「我的资产」（精修）；版本存 `projects/<folder>/revisions/`（v001/v002/…，`revisions_prev` 保留旧系列）。
- **实测**：单测 `tests/test_model_edit.py` 5 passed（尺寸/材质/减面/改名/切底/贴图/回退/重置基线/handler）；
  真浏览器 Edge/CDP（robot 79,922 面）：高度 60 → `[46.93,25.16,80] → [35.2,18.87,60] mm`（v002/v003，水密）；
  回退上一版 → v001（80mm）；截图 `p0a-shots/110-112`。
- **文件**：`backend/model_edit.py`、`app.py`（`on_model_edit_apply/rollback/undo/refresh`）、`ui/layout.py`、
  `tests/test_model_edit.py`、`docs/MODEL-EDIT.md`。
- **边界**：外部重新生成 3D 会重置基线（旧版存 `revisions_prev`）；贴图为正面投影+UV（多视角 PBR 仍走能力工作台）；
  切底 auto 无平底回退 6mm；改名只改版本/资产标题；未做并排对比 UI。

## v5.26.0 — 模板 · 一键同款（P0-3：5 模板，旧侧栏新折叠）

- **位置**：旧「创作空间」→ 右侧 **模板 · 一键同款**（旧墨绿折叠；不换 UI/不新增页）。
  选模板 → 上传参考图或改提示词 → **一键同款**；结果进当前作品候选/对话/「我的资产」。
- **5 模板**：
  - 🧍 手办化：参考图 → 3D 手办（Hunyuan3D Mini；真机 3D 走通，见发布记录）；
  - 🖼 抠图换背景：BiRefNet + 浅色背景；真机 7.9s（抠图 3.1s），自动设为当前参考图；
  - 😀 透明贴纸/表情包：抠图 + 白描边 14px；真机 9.7s，透明底 903×915；
  - 📦 产品图：提示词 → 棚拍产品图；真机 30.4s / 3 张候选 / 512²；
  - 🗿 3D 摆件：提示词 → 出图 → 自动选第一张 → 3D 摆件。
- **文件**：`backend/templates.py`、`backend/image_workshop.py`（`make_sticker`）、`app.py`（`on_template_pick`/`on_template_run`）、
  `ui/layout.py`、`ui/image_workshop.css`、`tests/test_templates.py`（6 条）、`docs/TEMPLATES.md`。
- **实测**：`probe_fast.py`（快模板 7.9s/9.7s）、`probe_product.py`（产品图 30.4s/3 张候选）、
  真浏览器（开发 7875，Edge/CDP：模板面板 → 上传 → 一键同款 → **手办化 3D 真机 294.1s**，GLB 31.2MB / STL 9.5MB / 199,998 面）；
  截图 `p0a-shots/100-104`（贴纸/换背景/产品图/手办化 3D/模板面板）；全量 pytest 见下。
- **边界**：手办化=参考图直接 3D（不经过 2D 重绘）；3D 摆件自动选第一张候选；3D 约数分钟（本机 V100 中位约 4 分 15 秒）；
  模板参数 v1 固定（抠图背景 #f2ede2、贴纸 14px）；独立对比/版本 UI 未做（复用候选/P0-A；P0-6/P1）。

## v5.25.0 — 拆件/打印检查接入「一键处理当前模型」+ 对话（P0-4 子集）

- **一键处理当前模型**（旧右侧折叠）新增 3 个选项：**拆成两件（双销 + 3MF）**、**拆成三件（双销 + 3MF）**、**打印检查**；
  当前模型为 STL/GLB 时点「开始」即跑，无需再上传。
- **对话直通**：说「拆成两件并做打印检查」「拆成三件」「沿 x 轴拆成两件不要销」「打印检查当前模型」等，
  `capability_router` 识别 → `handlers_capability` 执行；拆件结果写入当前项目 `parts/`（逐件 STL/3MF/GLB/报告/ZIP），
  ZIP 登记进「我的资产」（新类型 `parts` 🧩）；打印检查写 `parts/print_check_*.json` 并回检查结论。
- 参数可从话里捞：2/3 件、沿 x/y/z、不要销/不加销、间隙 0.x；无模型或「生成一个新东西」不误触。
- 文件：`backend/capability_router.py`、`ui/handlers_capability.py`、`ui/layout.py`、`backend/assets.py`、`backend/asset_ui.py`、
  `backend/asset_ops.py`、`tests/test_split_route.py`、`docs/PART-SPLIT-PRINT.md`。
- 实测：真浏览器（开发 7875，Edge/CDP）当前项目 robot 模型：
  「拆成两件并做打印检查」→ 4.01s、2 件、1 销、8/10、ZIP 落在项目 `parts/`、资产 id `37fc63282a4f`；
  「打印检查当前模型」→ 0.7s、79,922 面、水密✓、壁厚 min 2.74mm、PASS、报告落盘；
  截图 `p0a-shots/90-chat-split.png`、`91-chat-print-check.png`；下拉选项经 `/config` 校验 7 项齐全。
- 边界：拆件不替换当前模型（避免误改）；快速动作的「拆成两件/三件」固定默认参数，细调（轴/间隙/销径）走对话或能力工作台；纯 CPU。

## v5.24.0 — 拆件 / 双销连接件 / 打印检查 / 3MF（旧创作空间 · 能力工作台⑥）

- **入口**：旧「创作空间」→ 更多工具 → 能力工作台 → **⑥ 拆件 / 打印 3MF**（原⑥我的资产顺延⑦）；旧 UI 其余不动。
  命令行 `python tools/part_split.py --mesh model.stl --parts 2`（同代码，`--print-only` 只检查）。
- **自动拆件**：Z/X/Y 切 2–3 件；候选切面按体积均衡/水密/碎片择优；每件取最大连通体、切面封口、碎片入报告。
  robot 4.2s → 2 件 55,820/25,910 面（切面 52mm）；owl 5.0s → 2 件 39,160/44,372 面（切面 36mm）；均水密/单连通。
- **连接件**：相邻件自动加双销+销孔（防转；截面窄自动单销）；销径按截面自适应（2.2–5mm）、销高 8mm、
  单边间隙 0.4mm；owl 2 销（r=5）防转 PASS；robot 截面窄 1 销（防转 WARN）。
- **打印检查**：水密/单连通/尺寸≤上限/壁厚抽样（射线，提示）/连接件/防转/碎片；`printable` 闸门。
- **导出**：逐件 STL（落床居中）、`assembly.3mf`（多 object 装配坐标，XML 解析验证）、`assembly.glb`（Y-up 预览）、
  `split_report.json`、`README.txt`（装配顺序/打印建议）、ZIP（3.3–3.6MB）。
- **文件**：`backend/part_split.py`、`tools/part_split.py`、`tests/test_part_split.py`（5 条）、`docs/PART-SPLIT-PRINT.md`；
  `backend/capability_ui.py` 新增 tab；`outputs/audit/2026-12-18/{creation/12-CREATION-ROADMAP.md,RELEASE-5.24.0.md,p0a-shots/80-82}`。
- **验证**：旧 UI Edge/CDP 真 E2E（上传 robot.stl → 拆件 4.26s → 装配 Model3D/ZIP 3.3MB/报告）；全量 pytest 见下。
- **边界**：壁厚为抽样提示（robot 尖角 0.42mm WARN）；自动切面未做应力/外观/支撑；窄截面单销；3MF 装配坐标；
  榫卯/卡扣/螺丝柱/自动排盘/语义拆件待 P1；纯 CPU，6GB 可跑。

## v5.23.1 — 依赖补齐：requirements 加 xatlas（贴图/抠图之外的新装环境）

- 5.23.0 的图片工坊/旧「按描述改图」/P0-A 贴图都会用到 `xatlas`（本地 venv 已有 0.0.11），
  但 `requirements.txt` 漏列 → 干净安装/CI 上 `test_skeleton_texture`、`test_suite_p0a` 贴图用例失败。
  现补 `xatlas>=0.0.9`；运行代码无改动。
- 验证：全量 1342 passed / 6 skipped（本机）；CI 见 GitHub Actions。

## v5.23.0 — 图片工坊：抠图 / 换背景 / 局部重绘·消除（旧创作空间内；参考 ComfyUI + 国内商业化）

- **位置**：旧「创作空间」→ 右侧 **参考图修改** 折叠面板内新增「图片工坊」（不改默认 UI/不新增页面；新控件 CSS 压回旧墨绿主题）。
- **抠图**：本机 ComfyUI 原生 BiRefNet（`LoadBackgroundRemovalModel→RemoveBackground→InvertMask→JoinImageWithAlpha`），
  3.1s（冷 6.2s）/4.6GB；输出透明 PNG + 白底预览，自动设为参考图可直接「生成 3D」。
- **换背景**：抠图 + PIL 纯色/自定义背景图（cover 裁切），秒级、干净；6GB 可试。
- **局部重绘 / 消除**：ImageEditor 涂抹（红笔刷/橡皮/撤销）+ 提示词（留空=消除）；Z-Image masked inpaint
  18.6–31.5s / ~17GB（仅 V100/≥16GB）；**绕开 `build_workflow('image')` 的 z_image/sdxl 静默忽略 mask bug**；
  遮罩阈值+膨胀（MaxFilter 15）与 8 倍数/≤1024 对齐；结果回写当前项目/对话/候选/参考图。
- 新增：`backend/image_workshop.py`、`ui/image_workshop.css`、`tests/test_image_workshop.py`、`docs/IMAGE-WORKSHOP.md`；
  `ui/layout.py`、`app.py` 增量接线；`outputs/audit/2026-12-18/creation/{10-comfyui-bench,11-cn-commercial,12-CREATION-ROADMAP}.md`。
- 实测：cutout 0.6–3.1s；bg 7.2s（含抠图）；inpaint 30.6s；Gradio handler 三模式 18 输出/state/对话正常；
  Edge/CDP 真浏览器 ImageEditor 上传→执行→结果/下载/对话/候选通过；截图 `p0a-shots/70-image-workshop-ui.png`。
- 边界：Z-Image 重绘偏温和（无专用 inpaint 通道）；边界硬边；AI 生成式换背景不默认（有锯齿）；
  视频本机无权重、高清放大无模型（见 roadmap P1）；6GB 仅抠图/换背景。

## v5.22.1 — 默认 UI 恢复为「创作空间」；P0-A 能力全部保留为可选

- 撤销 5.22.0 对默认入口的改动：移除 `/suite` 跳转与启动时自动拉起 7870；`7860` 默认界面、布局、交互
  与 5.21.3 完全一致（旧 UI 文件一行未改）。所有既有能力（出图/建模/绑骨/贴图/精修/多视图/动画/3DGS/
  资产库/模型库/Agent/Studio/打印）保留。
- P0-A 可编辑资产能力完整保留、只是不再默认出现：`backend/suite/`（Project/Version/Op、6 类直接编辑、
  自然语言修改、版本/对比/回退）、`tools/suite_server.py`、`ui/suite/`、`tests/test_suite_p0a.py`、
  `docs/SUITE-P0A.md`、演示数据 `outputs/suite/`（owl 6 版 / robot 3 版）。
  需要使用时可手动启动：`.venv\Scripts\python.exe tools\suite_server.py`（127.0.0.1:7870）；
  不影响 7860 旧界面，也不改旧能力数据。
- 测试：全量 1336 passed / 5 skipped；`test_suite_p0a.py` 10 passed。

## v5.22.0 — P0-A 可编辑资产：3D 创作套件（直接改模 / 自然语言修改 / 版本回退）

- **新入口**：`http://127.0.0.1:7870/`（或 `http://127.0.0.1:7860/suite`）；ForgeForm 启动时自动后台拉起；
  新增 `backend/suite/`（store/ops/agent/service/server）、`tools/suite_server.py`、`ui/suite/`、`docs/SUITE-P0A.md`。
- **可编辑资产**：把旧项目 / gallery 作品导入为独立工作副本（不改原文件），`outputs/suite/<id>/suite/` 下保存
  `project.json` + 追加式 `versions/vNNN/{model.stl,model.glb,meta.json}` + `refs/` + `uploads/`。
- **6 类直接编辑（纯 CPU，不重跑生成模型）**：尺寸（高度/宽/深/倍数）、切底（自动/指定 mm，切面封口）、
  减面（目标面数/比例）、颜色+金属度+粗糙度（PBR 平涂）、参考图投影贴图（正面投影+UV 烘焙）、改名。
- **自然语言修改**：`把高度改成 60 毫米，然后减面到 2 万`、`改成红色，哑光`、`切掉底座`、`用参考图贴图`、
  `改名为夜灯`；同句多 op 逐个版本，相邻材质合并；Agent 与按钮共用同一 op 栈与版本记录。
- **版本/回退/对比**：每次编辑追加版本、旧文件永不覆盖；可预览任意版本、双版本指标对比、回退（只改 active）、
  下载任意版本 GLB（Y-up、PBR/贴图）与 STL（mm、Z-up）。
- **3D 工作台 UI**：三栏（作品目录/Three.js 视口/编辑·对话·版本）+ 版本胶片条 + 导入抽屉 + 指标/预览条；
  离线可用、无 CDN；V100 空闲、零 GPU 依赖（xatlas 贴图烘焙 CPU 数秒）。
- 实测：`gallery-1216/owl` 80k 面导入 → 高 60mm → 自动切底 54mm → 朱砂红哑光 → 减面 3 万 → 参考图贴图
  （6 版本）；`robot` 70mm/古铜金金属；全链路水密保持。
- 测试：`tests/test_suite_p0a.py` 9 条（解析/单位、op、材质/贴图、版本/回退、上传、HTTP、越界、
  GLB Y-up/PBR）。

## v5.21.3 — 邮箱 #174/#175：下载源记忆与 ModelScope 文件清单；提示词/星枢两处修复

- **#174 下载慢/卡住（SSD-1B 18 文件 24min）**：应用笔记本补丁——`_stream_download` 错误分类
  （400/401/403/404/405/410/451 立即换源；URLError/408/425/429/5xx 最多 3 次，429 尊重 Retry-After）；
  `fetch_one` 跨文件记住源成功/失败（死源降级/拉黑）；`rank_file_sources` 返回测速；探活失败不再直接退出；
  SSD-1B 加 ModelScope 映射；ModelScope/Gitee 小文件流式不再用 HEAD etag 做 If-Match。
- **本轮补充（服务端实测发现）**：HF API 429/超时时仍会卡在“所有候选源均无法列出文件”；新增
  `list_files_modelscope()` 直接走 ModelScope files API 递归取证文件清单（SSD-1B 18 文件/4.16GB），
  HF 列文件全失败时自动切 MS 清单（MS 源优先，跨源按大小校验）。本机在 hf-mirror 429 + HF 超时下
  SSD-1B `vae/config.json`、`tokenizer_2/merges.txt` 下载成功（100s，含失败重试）。
- **#175 提示词/星枢 502**：应用笔记本补丁——`tools/ff_llm.py` 请求进行中登记 `busy`，空闲循环不再把
  正在生成的 llama-server 杀掉；`backend/describer.py` 兜底词表补 动漫人物/动漫角色/卡通人物/卡通角色/人物/角色 与
  卡通/动漫/机械风 风格词（修「机械风格的动漫人物」→ mechanical part）。
- 测试：下载/安装/提示词相关 **78 passed**；新增 `test_fetch_model_resilience.py` 8 条、
  `test_ff_llm_idle.py`、`test_fallback_prompt_humanoid.py`；全量见下。

## v5.21.2 — 安装器不再卡在 PyTorch/pip/LLM：按实测吞吐选源（不是重试）

- **PyTorch 轮子（最大瓶颈）**：`fetch_torch_wheels` 之前只接受阿里云源；`rank_sources` 实测官方
  56MB/s、SJTU 35MB/s、阿里云 **0.06MB/s**，官方/SJTU 被 helper 拒绝后只能落到阿里云，2.48GB 轮子
  要数小时。现在允许官方/SJTU/阿里云三个源，实测官方多连接 **77.8MB/s，2.48GB 用 32s**（整步 55.7s）。
- **pip 基础依赖**：`netcheck.probe_pypi` 原按首字节延迟选源 → 选到阿里云（实测下载 0.66MB/s）；
  改为**真下 2MB 轮子样本按吞吐排序**（pypi/USTC/腾讯/阿里云/清华），选最快源；`net-cache` schema v3；
  实测同一 30MB gradio：阿里云 45.3s vs pypi 3.0s。
- **星枢 2B LLM**：`fetch_xingshu` 原走 Ollama registry 单连接 **1.36MB/s**（1.27GB≈16min）；
  改用同模型同量化 unsloth Q4_K_M（ModelScope 主源 + hf-mirror 回退，SHA256 校验），实测
  **1.22GB 用 14s（89.9MB/s，SHA 通过）**；老 Ollama 文件仍识别为已存在，`--url` 兼容。
- **ModelScope 分片 412**：MS CDN 的 `X-Linked-Etag` 与 GET ETag 不一致，分片带 `If-Match` 会 412；
  分片请求不再带 `If-Match`（仍按 HEAD etag 绑定版本），xingshu/大文件多连接恢复。
- **升级合并**：`_merge_into` 遇到被锁且同大小的文件跳过（如运行中的 motion_pack.py），不再整单失败。
- 测试：torch/pypi/xingshu/merge 相关 38 passed；全量见下。

## v5.21.1 — 修邮箱 #167：5.21.0 全新安装失败 + 对话 503（文字先出后报错）

- **全新安装失败（P0）**：`_download_models` 之前只让 FLUX/Hunyuan 走 `auto`，SD1.5 被钉成 `--mirror hf`，
  本机连 huggingface.co 超时 → 列文件失败 → 整单失败。现在**所有仓库统一 `auto`**（hf-mirror 优先、HF 兜底，
  FLUX/Hunyuan/SD1.5 走多主机分流）；SD1.5 增加 ModelScope + Gitee hf-models 映射；文件列表遇到
  429/502/503/10060 等瞬态错误**同源重试一次**再换源。
- **失败提示**：模型下载失败时把最后一条真实原因（如「所有候选源均无法列出文件」）写进任务详情与异常，
  不再只显示“退出码 1”。
- **对话 503（文字已输出后追加报错）**：应用邮箱附带的 `tools/ff_llm.py` 补丁——子进程输出统一
  `encoding="utf-8", errors="replace"` + `stdout or ""` 兜底；`load()` 失败清端口重试一次；`/health` 带 `last_error`；
  启动先探活防 Windows 同端口多实例。`tests/test_ff_llm.py` 10 passed。
- 测试：`test_studio_bundle_integration` 新增「manifest 全 auto」「下载失败带原因」断言。

## v5.21.0 — 第三个模型镜像：Gitee hf-models（Hunyuan 实测 4.7MB/s）

- 新增 **Gitee hf-models** 第三主机：`tencent/Hunyuan3D-2mini` → `hf-models/Hunyuan3D-2mini`
  （`raw/main`，LFS 无 Range，单连接实测 **4.72MB/s**），2.1 同映射；FLUX.2 的 Gitee 镜像仅 0.01–0.19MB/s，不启用。
- `fetch_model`：`gt:` 源优先于 HF/MS（Gitee LFS 不支持 Range 探测，按已知实测排序）；`auto` 现在按文件在
  HF / ModelScope / Gitee 三主机间分流；Hunyuan 与 FLUX 都走 auto。
- 三主机合计实测：HF 3.22 + MS 3.06 + Gitee 4.72 ≈ **11MB/s**；19GB 模型预计 **~30–40min**（样本折算，未整包实跑）。
- 5.20.1 的 4 仓库并发/线程参数保留；测试新增 Gitee 映射/URL 断言。

## v5.20.1 — 4 仓库并发数恢复 4；模型测试对齐

- 5.20.0 把 `workers` 固定为 2，4 个模型仓库的 starter 场景只剩 2 路；恢复 `min(4, 仓库数)`（2 仓库仍是 2 路）；
  2 仓库测试改为 `threads=8 / file-workers=2`；全量测试恢复全绿。

## v5.20.0 — 模型下载提速：ModelScope + HF 双主机分流、并发调优

- **双主机分流**：`fetch_model` 新增 ModelScope 源（FLUX.2 Klein 4B 同仓库；Hunyuan3D-2mini/2.1 →
  `AI-ModelScope/...`）；`fetch_bundle` 首个 MS 仓库用 auto（大文件交替走 HF / ModelScope，单文件 MS 4 线程 / HF 8 线程），
  其余仓库走 `hf`；避免所有连接挤在同一主机（实测 MS 8+ 连接会卡）。
- **实测**（本机，2026-12-18）：HF 直连 160MB 4 线程 2.16MB/s → 16 线程 3.22MB/s；ModelScope 4 线程 3.06MB/s；
  HF+MS 并发 569MB 样本 3.54MB/s；模型清单 19GB 预计从 ~2–4h 降到 ~40–60min（未整包 19GB 实跑，按样本折算）。
- **其他**：`hf-mirror` 现 308 跳 HF，自动回退已覆盖；`pydeps`（PyTorch 4GB）仍走官方 53MB/s 级源；
  `xingshu` 1.27GB LLM 单连接 1.36MB/s 未改（仅 minimal/starter 用）；已装模型仍跳过不重下。
- 测试：`test_fetch_sources.py`（MS 映射/URL/X-Linked-Etag）、`test_fetch_model_integrity.py`、`test_fetch_bundle.py` 全过。

## v5.19.1 — 一键下载直取 Gitee（实测 52.4s → 9.7s）

- `ff_boot._install_fast` 在站点清单给出 bytes/sha 时**跳过慢镜像 HEAD 探测**，直接下 Gitee 精简 zip（5.7MB），
  SHA256+CRC 校验；失败再回退站点/gh-proxy/GitHub。本机实测一键包 **52.4s → 9.7s**（下载 7s + 解压 2s）。
- 动作素材 16.9MB 仍按需：首次动作追踪时从 Gitee 拉取并解压到 `ui/perform/mp`（不占一键下载时间）。
- 站点/Gitee/GitHub 同步 5.19.1；老用户升级保留已有动作素材。

## v5.19.0 — 一键下载提速：精简主包（22.7MB→5.7MB）+ 动作素材按需下载

- **主包瘦身**：`ui/perform/mp`（MediaPipe hands/face + WASM，约 35MB 原始 / ~20MB 压缩）拆成独立
  `forgeform-motion-<tag>.zip`；一键包只带核心，首次点「手势与面部追踪」时才按需下载（约 20MB，走最快源，SHA 校验）。
- **下载路径**：不再默认单连接流式拉 47MB tar；改为 **zip 优先 + 探测最快源 + 单连接**（避免 8 连接被限速/卡尾），
  SHA256/zip CRC 双校验；tar 流式仅作兜底。实测本机旧路径 **52.4s**（47.2MB / 2.0MB/s，Gitee tar 单连接）。
- **新 API**：`GET /api/motion/status`；`POST /api/motion/ensure`（Studio token，下载并解压到 `ui/perform/mp`）；
  动作工坊启动追踪前自动检查，缺失时显示“首次使用：下载动作追踪素材…”再加载模型。
- **站内/安装**：`forgeform-latest.json` 增加 `motion_pack`；setup/boot 包、zip/tar 按精简版发布；Gitee/GitHub 同步。

## v5.18.3 — 深链结果同步质量档

- 打开历史/深链结果时同步质量档（report.quality），避免“精细结果 + 下拉显示快速”的错位；场景模式质量文案同步。
- 用户视频实跑补充：`VID_20261217_200337.mp4`（24s 桌面/金属罐/房间）场景 fine：60 帧抽帧、COLMAP 定位 36 帧、
  458,044 高斯、29.7MB PLY、留出 PSNR 18.82 dB；物体 fine（6s）：249,712 高斯、21.04 dB；
  详见 `outputs/audit/2026-12-17/RELEASE-USER-VIDEO.md`。

## v5.18.2 — 场景结果深链同步重建模式

- 从作品库/Agent 链接打开场景结果时，高斯页自动把「重建模式」切到「场景」，质量档文案/时长范围/模型按钮同步；
  不再出现“结果是场景、模式显示物体”的错位。

## v5.18.1 — 作品库自动刷新新场景/高斯结果

- Studio 作品库打开时自动触发一次「刷新」，新完成的场景 3D 高斯/Office 产物不再等手动点刷新或重启 App；
  实测安装版：进入 `#assets` 自动从旧 6 卡刷新为含「场景 3D 高斯」卡片（153,604 高斯 / 21.43 dB / 40 机位）。
- 版本号 5.18.0 → 5.18.1；场景模式/调研内容见 v5.18.0。

## v5.18.0 — 场景级 3D 高斯：COLMAP 多帧 + 场景模式；Remy/开源方案调研

- **场景模式**：高斯页新增「物体 / 场景」；场景支持 8–60 秒视频、40/60/80 帧，COLMAP 4.2.1 CPU
  做多帧 SfM 位姿/稀疏点，ForgeForm 训练器做 12 锚点多视角深度 + 两阶段优化；首次自动下载 COLMAP
  （约 106MB，缓存 `runtime/engines/colmap`；可用 `FF_COLMAP` 指定）。
- 实测（桌面/花/背景房间，竖屏 4K）：fast 12s/40 帧 → 153,628 高斯 / 21.34 dB / 3.2min（UI，全程）；
  fine 24s/60 帧 → 386,144 高斯 / 25.0MB PLY / 21.37 dB，COLMAP 7.6min + 训练 44s。
- **调研**：Remy（KIRI）为闭源手机 App（AREngine 逐帧位姿/轨迹球引导/端侧稠密点云预览/云 3DGS）；
  开源 OOOSplat/Brush 依赖 Vulkan，本机 V100 是 TCC 无法训练；纯 PyTorch 3DGS 场景太慢；
  gsplat/官方 3DGS 需 Windows CUDA 自编。完整对比见 `docs/SCENE-3DGS-RESEARCH.md`。
- **Agent/作品库**：`gaussian_rebuild` 增加 `mode=scene`；说“把 … 转成场景 3D 高斯”走场景路由；
  作品库/列表区分「场景 3D 高斯」；单文件上限 64→160MB。
- 测试：新增 `test_gs_scene.py`（COLMAP 解析/场景校验/接线）；更新 Agent/UI 测试；全量见实装记录。

## v5.17.0 — 铸想能力 × 3D 高斯：模型→高斯、Agent 工具、作品库/深链

- **模型 → 高斯**：高斯页新增「从铸想模型生成」；选 GLB 后由本机 Three.js 渲染约 120° 环绕 WebM，
  自动进入高斯重建。猫头鹰 GLB 实测 55.6s / 221,536 高斯 / 13 机位 / 留出 PSNR 29.73 dB。
- **WebM 兼容**：修复 MediaRecorder WebM（OpenCV 报 fps=1000、帧数异常）导致“无法读取视频”；
  非标准 WebM 改为整段解码并均匀采样 29 帧。
- **对话/Agent**：新增 `gaussian_rebuild{path,start,duration,quality}`、`gaussian_list{limit}`；
  说“把 <本机视频> 转成 3D 高斯，精细档，4 秒”走确定性路由后台开始；能力目录新增「3D 高斯」。
- **作品库/深链**：作品库新增高斯卡片（预览/高斯数/PSNR/PLY/SPLAT/参考图）；交互预览走
  `Studio#gaussian?id=<结果ID>`，高斯页支持 `?id=` 直达指定结果。
- 测试：新增 `test_gs_agent.py`、`test_gaussian_gallery.py`，扩展 `test_gaussian_studio.py`；
  全量测试与实装验证见 `outputs/audit/2026-12-17/RELEASE-5.17.0.md`。

## v5.16.0 — 视频转 3D 高斯：两阶段训练、大角度补点、原图对照

- Studio 新增「视频转 3D 高斯」页（`/perform/gaussian.html`）：本机视频片段（1–12s、≤2GB、≤4K）
  → 相机位姿 → 多视角深度 → 可微各向异性高斯 → WebGL 交互预览 / PLY / SPLAT / report 导出。
  单任务队列、进度、取消、最近 24 项历史、token 鉴权、临时视频清理，全程不联网。
- 精细/超清两阶段：低分辨率几何预热（340/480 步）→ 长边 768/1024 细分训练（950/1650 步），
  多视角锚点从 9 增至 12（首尾 + 参考 + 9 个均匀内点），遮挡补点更密，改善大角度空洞与局部缝隙。
- 实测（V100 32G）：小船 PSNR@384 23.83→25.41 dB、−40/+40° 未覆盖 15.7/23.8%→14.7/19.1%；
  工作台 24.81→24.71 dB、未覆盖 17.4/20.9%→8.6/12.9%；花束 24.18→28.03 dB；
  超清 1024 档实测 540,964 高斯 / 69s / PSNR@384 25.30；4K 花束 UI 实测 47.1s / 241,936 高斯。
- 「原图对照」：训练参考帧保存为 `reference.jpg`（可导出）；UI 一键对照参考机位原图，
  拖动/滑动机位自动返回重建；旧结果无该文件时自动隐藏，不产生 404。
- 预览补缝：较宽低透明度高斯填补细缝，**只影响 WebGL 预览**，导出数据保持真实。
- 修复：打开高斯页时自动启动片段误拉创作空间（补 `$` 桩兼容）；`test_studio_auto_launch_once` 恢复通过。
- 测试：`tests/test_gaussian_studio.py` 覆盖路由/token/越界/静态空白帧/合成导出/原图对照接线。
- 注：本机无可用 Docker GPU/3DGS CUDA 扩展，采用 OpenCV+PyTorch 短基线重建；未拍到的背面/大角度外沿仍会缺失，
  动态主体可能重影；详见 `docs/GAUSSIAN.md`。

## v5.15.1 — 一键安装默认非 C 盘；桌面只建一个 ForgeForm 文件夹

- 安装路径规则集中到 `boot/install_paths.ps1`，`ff_boot.py` 同步实现：
  D 盘（≥30GB）→ 其它非 C 盘（≥30GB）→ 非 C 盘（≥10GB）→ **只有 C 盘有空间才** `C:\Users\<用户>\ForgeForm`；
  CD-ROM/网络盘不参与。
- 选桌面 → `桌面\ForgeForm`（程序/模型/作品全部在一个文件夹里，不再把 backend/models/outputs/projects 等散落桌面）；
  选盘根 → `<盘>:\ForgeForm`；选用户目录 → `<用户目录>\ForgeForm`；其它子目录保持用户选择。
- 修复文件夹选择器：默认目标不存在时不再悄悄回落到桌面；改为从已存在的父目录（如 `D:\`）打开，
  选父目录/盘根后自动归一到 `D:\ForgeForm`；选择器提示默认位置与桌面规则。
- 便携 Python 与安装缓存从 `%LOCALAPPDATA%\ForgeForm` 移到安装根目录 `.installer/`，
  装在非 C 盘或桌面时不再额外占用 C 盘/散落第二处。
- 安装完成提示修正为「铸想 ForgeForm」；`boot/README.txt`、站点 `/foundry`、`docs/INSTALL-PATHS.md` 同步说明。
- `forgeform-setup.bat` 载荷新增 `install_paths.ps1`；`forgeform-boot.zip`/`forgeform-setup.zip` 同步重建。
- 新增 `tests/test_installer_paths.py`（默认盘优先级、仅 C 回退、桌面/盘根/用户目录归一化、
  ff_boot 桌面安装只生成一个 `ForgeForm` 文件夹、setup 载荷含路径规则）。

## v5.15.0 — 移除独立 Agent Pro 模块

- 独立 Agent Pro 客户端/安装包/下载入口整体移除：删除 `backend/agent_pro.py`、
  `tools/agentpro_web_templates.py`、`docs/AGENTPRO-INTEGRATION.md`、`docs/AGENTPRO-WEB.md`；
  UI 去掉「Pro 能力」「下载 Agent Pro」与本机安装检测；站点下架 `ZYKT-Agent-Pro-Setup-*.exe`、
  `agent-pro-latest.json`，manifest 不再带 `agent_pro`。
- 原先集成进铸想的 19 个本机能力保留，统一改称**本机增强**：工具 `local_status` 取代 `agentpro_status`，
  能力卡片分组「本机增强」，按钮「本机能力 / 状态 / 体检 / 检查更新 / 验证」，终端开关 `local_shell`；
  旧问法“Agent Pro 现在能做什么”仍落到 `local_status`。
- 截图默认目录改 `outputs/local_tools/`；`web_fetch` UA 改 `ForgeForm-LocalTools/1.0`。
- 新增 `docs/LOCAL-TOOLS.md`；`tests/test_agentpro_removed.py` 守卫独立模块/下载/品牌已移除；
  `tests/test_local_tools.py` 覆盖 19 工具与路由。

## v5.14.1 — 实装启动与安装器编码修复

- 实测把 5.14.0 安装进 `D:\ForgeForm` 后，直接 `python app.py`（GBK 控制台）在配置自愈打印
  `🔧` 时抛 `UnicodeEncodeError` 退出。`app.py` 启动时把 stdout/stderr 设为 `errors="replace"`；
  `boot/ff_boot.py` 同样处理，GBK 下安装/覆盖不再因 `✓`/emoji 崩溃。
- 实装验证：`D:\ForgeForm` 由 5.9.4 覆盖安装到 5.14.1（保留 config/models/projects/outputs），
  7860/7861/7862 改用安装目录启动；补装 `openpyxl`/`pypdf` 到其 `.venv`；动作工坊 `/perform/` 与
  `#perform` 实测通过；`/__forgeform_id` root=`D:\ForgeForm`、version=`5.14.1`。

## v5.14.0 — 动作工坊 + 环绕贴图与蒙皮修复

- Studio 新增「动作工坊」：本地 Three.js + MediaPipe（模型/ WASM 全部随包离线），支持导入 GLB、
  环绕贴图、自动骨架绑定、摄像头或本地视频的人脸/手势追踪、动作录制、回放与带骨骼动画的 GLB 导出。
  视频与摄像头画面不上传；CSP 限制外部资源；`/perform/` 静态路由带目录越界校验。
- 贴图：新增按模型轮廓分层的环绕展开（`profile/atlas/unwrap`）与只去除边框连通背景的 matte，
  改善侧面拉伸、横向条纹和背面重复五官；保留模型原贴图/材质，可一键恢复。
- 蒙皮：修复抬手时腰/腿被手臂权重拉扯；`skeleton_skin` 保留 GLB 内嵌贴图与 TEXCOORD_0，
  修正 accessor bufferView 索引与 GLB binary blob 长度；导出含蒙皮、贴图和动画。
- 研究/验证：Codex 用本地引擎实际生成猫头鹰/机器人/蘑菇小屋 3 款模型（84,996 / 79,922 / 85,000 面），
  STL 均 80mm、单连通、水密；动作工坊用真人舞蹈视频实测 154 帧（面部 136、手势 87），
  导出 GLB 含 5 条骨骼动画轨道；保留 `outputs/gallery-1216/` 对比页与模型。
- 仍有限：快速挥手/遮挡偶发丢跟踪；单张正面图的背面纹理为估算；不支持逐指/完整全身动作捕捉；
  导出动作 GLB 以展示为主（打印请用 STL 导出）。

## v5.13.2 — 修复非桌面 Studio 重复拉起工作区

- 非桌面 Studio（普通页面/`--no-browser`）现在也会探测同 root 已在运行的 workspace 并复用，
  不再由页面 `autoLaunch` 在备用端口再起一个 `app.py`。
- 修复前实测：打开 7861 的 Studio 页面会在 7864/7865/7866 留下孤儿 `app.py`；修复后只保留
  7860 一个工作区，页面打开 7 秒无新实例、无新 registry。
- 补充回归：非桌面 Studio 复用同 root workspace；启动重试测试对齐三次身份探测。
- Agent Pro 网页工具实测修正：`web_fetch` 用 certifi CA 解决 venv HTTPS 证书校验失败；
  `web_search` 改用 Bing HTML（DDG 回退）并解码 Bing 跳转链接；真机搜索/抓取已通过。

## v5.13.1 — 验证后修正

- 实验预设 `sd_turbo` / `tiny_sd`：未预装权重时不再静默从 HuggingFace 拉取，直接给出可读报错；
  label/notes/推荐文案标明“需先下载权重”。
- CPU 尺寸语法：支持 `尺寸建模：球体，直径 40 mm。`、逗号/冒号/“请/帮我/一个”等写法；
  带盖等附加结构明确报“不支持附加结构”，不再只给泛化 HELP。
- 极致模式：只有 `kind=tray` 的应用显示“直接结束”；可见窗口的托盘应用不再出现无效 opt-in；
  apply/restore 前端超时放宽到 300s（UAC 等待）；回收后台内存文案补充开始菜单/搜索/输入法可能短暂卡顿。
- 本地桌面：`launch()` 增加跨进程等待（安装锁 + 身份复检），两个 Studio 首启不再各起一个 `app.py`。
- 实测：effects/cache-only 真实 apply→restore（SPI 4 项 True→False→True，无 UAC/应用/服务）；
  7860 真机 attach 成功且 `launch()` 未新增进程；全量回归见发布记录。

## v5.13.0 — 界面优化、CPU 尺寸建模、本地桌面接续

- **界面**：工作台重排、品牌/反馈动效（离线内联）、创作示例（可编辑、草稿保留、发送后收起）、
  移动端明暗切换、按钮/输入焦点、卸载按钮修复、桌面加载超时重试、状态/硬件/探活防重入与超时、
  后台暂停轮询、非 JSON 错误提示。
- **本地桌面**：`start.ps1 -Desktop` 即使工作区已在运行也进入 Studio；Studio 复用同 root 的
  工作区（含旧版无 `workspace_ui` 标签的 5.x 工作区），并加启动互斥，避免同装两份 `app.py`；
  `打开创作空间.bat` 与启动入口统一走 `launch-gui.ps1`。
- **CPU 尺寸建模**：`尺寸建模/精确建模` 直接生成收纳盒、长方体、圆柱、圆筒、球体、圆锥；
  支持 mm/cm、全角数字、壁厚校验；输出水密 GLB/STL，写入 `dimension_spec` 并在侧栏/流程条展示；
  不调用 LLM、不占显存。
- **极致模式**：支持资源管理器文件夹窗口、托盘应用（默认不勾选；隐藏 HWND 不再被无 opt-in
  发送 SC_CLOSE；勾选“直接结束”才终止）；新增 7 项可恢复服务；结果位掩码改用 0x41000000
  高字节标签；恢复保护 DeepSeek Harness（DSH）、ChatGPT（Codex 桌面）与 Codex。
- **实验预设**：`sd_turbo` / `tiny_sd` 可解析，但未预装权重；首次使用会按需从 HuggingFace 加载，
  未做 GPU 生图质量/低显存验证。
- **测试**：全量 1265 passed / 5 skipped（新增 CPU 尺寸、本地桌面、插件隔离、极致托盘/服务等回归）。

## v5.12.0 — Agent Pro 能力集成进铸想

- 铸想内置 Agent 新增 19 个 Agent Pro 原生工具（共 43 个）：本机文件/目录、应用列表、截屏、
  网页搜索/抓取、Word/PPT/Excel/PDF 阅读、长期记忆、技能、Agent Pro 状态，以及默认关闭的终端。
- 安全边界：读写白名单、写目录只允许桌面/文档/下载与 outputs/projects/workspace；密钥/配置文件
  任何路径拒绝；写文件自动 `.bak` 备份；网页抓取禁止本机/内网；终端需 UI 勾选 + `confirm=true`。
- 确定性路由：列桌面文件、截屏、看应用、读文档、搜网页、看技能、Agent Pro 状态、记住事实，
  不依赖小模型选对工具；其余由 LLM 从 43 个工具中选择。
- UI：「本地工具与诊断」新增 Agent Pro 说明、11 张能力卡片、「Pro 能力」按钮、终端开关；
  新增 `docs/AGENTPRO-INTEGRATION.md`。
- 依赖：`openpyxl`、`pypdf`。
- Gitee 镜像脚本 `tools/mirror_gitee.py`：`--asset` 可重复，一次上传 zip/tar/setup 等全部附件；
  仍需 `GITEE_TOKEN`（projects 权限）才能推送/建 Release。

## v5.11.2 — CI 测试依赖补全

- `requirements.txt` 增加 `pygltflib`（`tests/test_skeleton_skin.py` 与骨骼工具需要），
  修复 Windows CI 收集阶段 `ModuleNotFoundError: pygltflib`。
- `release.yml` 不再在发布后回写 `VERSION`：tag 已包含正确版本，避免每次发布都产生
  一个换行差异提交并与本地分叉。

## v5.11.1 — 依赖清单编码修复

- `requirements.txt` 原有一段 GBK 注释混在 UTF-8 文件中；Windows CI 的 pip 默认按 cp1252
  解码导致 `pip install -r requirements-dev.txt` 直接失败。已统一为 UTF-8。

## v5.11.0 — Studio 极致模式

- Studio 新增「极致模式」：预览可关闭的普通应用、可暂停的 Windows 自动服务、可临时关闭的
  UI 动画、空闲建模缓存/后台驻留内存；需要用户在对话框确认，涉及服务时走 UAC。
- 安全边界：一次性 120 秒 preview ticket、严格确认、应用/服务白名单、PID+创建时间+窗口集合
  校验、受保护进程/服务、UAC 取消先于任何变更；不写注册表、启动项、服务启动类型或配置文件。
- 退出恢复：桌面前关闭窗口先恢复，恢复失败弹窗并保持窗口；`shutdown`/`_die_soon` 记录失败并
  尝试恢复；非桌面 `serve_forever` 退出也走 `shutdown`。
- 修复：浅色激活态对比度、服务清单裁切、终端/安全/显卡控制面板保护名单、非 ASCII Studio token
  返回 403、恢复失败后对话框保留“重试退出”。
- Agent API：401/403/413 提前拒绝前先排空请求体，避免 Windows 上 RST 吞掉错误响应。

## v5.10.0 — Agent 内置 + 全流程修复 + 更新/下载统一

- **Agent 内置**：取消顶部四模式切换；底部统一为生成图片 / 只出图 / 生成 3D / 开始工作；
  对话不自动贴底，提供“回到底部”；所有产物统一在页面下方展示。
- **3D 关键修复**：候选选图/张数滑块读取当前会话 state，不再重置项目；
  `preprocess._fade_mirror` 不再把蘑菇柄等实体误判成水面倒影；
  有真实 GLB/STL 时查看器与文件卡正常显示。
- **Agent 能力**：新增 7 个 `forgeform_*` 运维工具；修复实体词被 `make_*` 抢走；
  补齐 compact prompt 的 13 个扩展动作；2B 工具探针 5/5；新增意图路由回归测试。
- **Agent API**：默认 token 鉴权、请求体/参数校验、下载内容与 SHA 校验；
  `start-all.ps1` 校验 7862 身份；`forgeform_status` 不再只看端口。
- **更新/安装**：`update.ps1` 改读站点 manifest（本站 + Gitee 镜像），校验 SHA、拒绝降级；
  `bootstrap` / `ff_boot` 站点清单优先；官网 `/foundry` 与首页一键安装改本站 bat + Gitee。
- **UI**：浅色/深色完整覆盖、主题切换按钮、折叠与移动端布局修复、glb/stl 查看器修复。
- **验证**：全量 pytest 1199 passed / 5 skipped；verify --fast 152/152；
  真实蘑菇链路出图→3D→STL 成功（蘑菇.glb 9.46 MB / STL 10.00 MB）。

## v5.9.4 — 一键安装入口 + 创作区按键统一

- 站点首页“下载一键安装（.bat）”改指向本站 `/downloads/forgeform-setup.bat`，
  源码入口改 Gitee；不再依赖 gh-proxy。
- 创作区顶部四模式条统一为胶囊；动作栏按钮统一高度/圆角/最小宽度，
  只保留主按钮高亮；移动端自动缩窄。
- 当前模式/生成/只出图/建模 在窄屏下同行换行，不挤压聊天输入。

## v5.9.3 — 参考图贴边保护 + 上市前检测

- `preprocess`：紧裁遇到贴边主体时保留整图；`_square` 额外留 8% 白边，
  避免手柄/薄壁被画布切断。
- 新增 `docs/上市前检测.md`：网络、生成质量、配置、风险项和售卖建议。
- 实测：修后 2mini 512 = 287 s / 1,991,652 面 / 水密；参考图 16 条相关测试通过。

## v5.9.2 — 默认安装走全自主装齐

- `boot/install.ps1` 在依赖/自检后自动执行 `tools/auto_setup.py`：
  按硬件选方案，自动补星枢、出图、建模权重；失败可重跑续装。
- `auto_setup` 默认不问问题；已能出图/建模时直接跳过，避免重复下载。
- `-NoDeps` 作为测试/快装开关，会跳过全自主下载。
- 本机 dry-run：V100 自动选 `standard`（FLUX.2 Klein 4B + 2mini，约 23 GB）；
  已装齐时返回“不需要再装”。
- 实测安装器 `-NoDeps`：20 s 级完成，应用可构建；全量不走 `-NoDeps` 时由
  auto_setup 接管。

## v5.9.1 — 本地默认只用星枢（不再回退 Ollama）

- `config.example.json` / 本机 `config.json`：`agent.provider=openai`，
  模型 `qwen3.5-2b-q4_K_M`，`models.llm.default_model` 同步为星枢 2B。
- `describer`：provider=openai 但星枢不可用时返回明确错误，**不再偷偷降级 Ollama**；
  `agent` 流式同理。
- 出图提示词扩写等非 Agent 调用，也走星枢的 OpenAI 兼容通道。
- 云端 API 仍保留；`agent_cloud.off` 默认切回 `openai`（星枢）。

## v5.9.0 — 内部能力目录 + 全能力入口

- 新增 `backend/capability_catalog.py`：对话/出图/建模/STL/PPT/Word/Excel/网站/
  骨骼/贴图/记忆/云端 API 统一目录，Agent 模式顶部显示卡片。
- Agent API 新增 `GET /agent/capabilities`；`/agent/run` 支持 `capability` 直调
  （chat / pptx / docx / xlsx / website）。
- Agent 工具新增 `rig_model` / `paint_model`：当前 GLB 直接绑骨/投影贴图，
  走纯 Python，不依赖 Blender/ComfyUI。
- 新增 `docs/CAPABILITIES.md`。
- 实测：能力目录 12 项；Agent 绑定 6 s / 17 关节；`app.build()` 通过。

## v5.8.0 — 本地只用内部能力 + 云端 API 接口

- 本地 Agent 默认只走铸想内部工具（出图/建模/Office/网站），不接 Agent Pro PC 控制。
- 新增 `backend/agent_cloud.py`：OpenAI 兼容云端接口配置、密钥 DPAPI、探活、切回本地。
- Agent API 新增：
  - `GET /agent/cloud`
  - `POST /agent/cloud`（base_url/model/key，可 probe）
  - `POST /agent/cloud/test`
  - `POST /agent/cloud/off`
- 新增 CLI：`python tools/agent_cloud.py status|set|test|off`。
- 云端模型只负责规划，工具仍在本地执行；密钥不写 config。
- 实测：mock 云端规划 → 本地生成网站 2.26 s；`agent_cloud` 配置/探活/切回通过。

## v5.7.0 — 网站/PPT/Office 与 Agent 专用 API

- 新增 `backend/agent_artifacts.py`：PPT（16:9、标题页/要点/备注/页码）、
  Word、Excel、响应式静态网站（index.html + style.css）。
- Agent 工具新增 `make_pptx` / `make_docx` / `make_xlsx` / `make_website`；
  “做一份…PPT / 做一个官网”走确定性路由，先用本地 4B 生成大纲，再落文件。
- 新增 `tools/agent_api.py`（默认 :7862）：
  `POST /agent/run`、`POST /agent/jobs`、`GET /agent/jobs/<id>`、`/agent/schema`；
  输入 goal/mode/artifact，输出 reply/artifacts/images/glb。
- `start-all.ps1` 自动拉起 Agent API。
- requirements 增加 python-pptx / python-docx / XlsxWriter。
- 实测：PPT 9.1 s、网站 5.5 s（4B 大纲）；Agent API 同步/异步均返回产物。

## v5.6.0 — Agent 基础能力实测 + 低显存建模保护

- 实测 Agent 基础链路（Qwen3.5-4B）：
  - 纯对话冷启动 5.17 s，热态 0.7 s；
  - 记忆召回 0.26 s；
  - 新建需求规划 1.38 s；
  - 改参数（80→100mm）1.13 s；
  - “生成一张…” → 真实出图 45.9 s；
  - “开始建模” → 真实 3D 390.5 s（2.1/512，1.57M 面，水密）。
- 修 Agent 生成句缺需求：模型只排 answer / generate_image 时，对“生成一张/一个…”
  自动补 `set_requirement`，不再被空需求挡回。
- 修低显存 Agent 误选 2.1：<12 GB 卡即使 agent 选了 `hunyuan21` 也回落 2mini。
- Agent Pro 4B PC 实测：`pc_list` 5.2 s、`pc_write` 0.35 s、`pc_read` 0.38 s。
- 全量测试保持通过。

## v5.5.0 — 显存只放模型：SQLite 记忆/技能 + 4B Agent

- 新增 `backend/agent_memory.py`：事实、历史、197 个技能说明进 SQLite；
  prompt 只取最近事实/命中技能/最近 8 轮，不再把大段上下文塞进显存。
- Agent 默认模型从 2B 换到 **Qwen3.5-4B Q4_K_M**（6 GB 卡可放）：
  实测 Ollama `size_vram=4.33 GB`、8K 上下文；纯对话热态 0.7 s、规划 2.2 s。
- 纯对话/规划 prompt 都注入长期记忆；`chat_reply` 关闭 JSON 模式，
  避免 4B 把回答包成 JSON。
- Agent Pro 模式新增下载按钮和本机安装检测（见 5.4）。
- 配置示例同步为 4B；模型缺失时仍自动回退已装模型。

## v5.4.0 — Agent 模式接入本地 Agent Pro

- Agent 面板新增「下载 Agent Pro」：检测本机安装版本；未装时给
  `ZYKT-Agent-Pro-Setup-2.0.9.exe` 下载链接。
- 本机实测 Agent Pro 1.1.4 源码部署：
  - 服务常驻内存约 65 MB；
  - `pc_list` 0.65 s、`run_shell` 0.53 s、`pc_screenshot` 2.61 s；
  - 2B 模型端到端任务（列桌面并回答）冷启动 **4.1 s**、热态 6.1 s。
- **未在笔记本实机跑**：当前无笔记本远程会话；6 GB 卡跑 Qwen3.5 2B Q4
  （约 1.9 GB 权重）在显存上可行，Agent Pro 本身只占 65 MB，但最终延迟需笔记本实测。
- 发现并记录：
  - `pc_list("Desktop")` 被当成裸文件名，会拼成 `Desktop\Desktop`；
    路径要写 `C:/Users/<user>/Desktop`。
  - 317 MB 安装包经站点直连实测约 **47 KB/s**，一键下载可用但耗时长；
    大文件需要 Gitee/分片或本地包。

## v5.3.0 — 四模式 + 只对话 + Agent 工具

- 创作空间顶部新增四模式：**对话 / 出图 / 建模 / Agent**。
- **只对话**：不进入出图/建模状态机，不产生动作计划；`agent.chat_reply`
  带 16 轮上下文 + 当前作品状态，只回答，不执行。
- **出图**：出图后不自动建模；要建模切「建模」或手动点。
- **Agent**：顶部面板接入 `tools/forgeform_agent.py` 的 status / doctor / update / verify
  四个稳定命令，JSON 直接显示；setup/repair 不在 UI 自动执行。
- 模式切换会取消待触发的自动建模，避免切到对话后仍偷偷建模。
- 实测：纯对话返回正常（JSON 自动解包），app.build 通过。

## v5.2.0 — Hunyuan3D 2.1 接入（可选最高画质）

- 启动自愈会给 `models.3d.hunyuan21` 自动补本地路径：
  `models/hy3dgen/hunyuan3d-2` 或 `D:/models/hy3dgen/hunyuan3d-2`；
- `firstrun` 支持 2.1 的 `hunyuan3d-dit-v2-0` + `hunyuan3d-vae-v2-0` 就绪判断；
- 实测 2.1 / 384 octree：**190.8 s，757,036 面，水密**（2mini 512 为 52 s / 413,768 面）；
- 默认仍是 2mini（速度优先）；需要最高细节在「建模模型」里选 `hunyuan21`；
- 安装仍走 tar 流式，20 s。

## v5.1.0 — 一键安装 118 s → 22 s

- Release 增加 `.tar` 资产；`ff_boot` 优先流式下载+解压，避免 Windows 上 658 个小文件
  用 `zipfile.extractall` 被 Defender 拖到 80 s。
- `install.ps1` 的 GitHub/镜像探测超时 8 s → 3 s。
- 实测：v5.0.0 完整安装 **22 s**（原 118 s，5.4×），`app.build()` 通过，doctor 11/11。
- 继续保留 zip 作为兜底；tar 解压后自动展平。
- v5.0.0 的「只出图」、ComfyUI checkpoint 能力探测、安装/卸载修复不变。

## v5.0.0 — 单独出图 + 能力实测 + 安装可靠性

- **只出图**：新增按钮，完整走生图，但立刻取消“出图后 5 秒自动建模”；
  用户满意后再手动点「生成 3D」，不再被自动流程替做决定。
- **能力探测修正**：`/capabilities` 不再只认 qwen21_ref 固定路径；
  ComfyUI checkpoint（本机 `sd_xl_base_1.0.safetensors`）能识别，
  image 从“未就绪”变为“就绪”；默认模型不可用时自动回退到可用模型报告。
- 一键安装/卸载修复延续：发布包展平、UTF-16 快捷方式清理、BOM。
- 全面审计 `docs/v5-全面审计.md`：真实基线、八项检查、可验证目标；
  明确不承诺“100000 倍”这种物理上做不到的数字。
- 实测：STL 转换成功（80,000 面）；全量 1166 passed；verify 152/152。

## v4.6.44 — 一键安装/卸载全链路修复

- `boot/install.ps1`：发布包解压后带 `forgeform-vX.Y.Z/` 顶层目录，安装器现在会
  自动展平到用户选的安装目录；之前依赖/自检/快捷方式都指向了错误层级。
- `backend/studio.py`：无 pywin32 时 `.lnk` 目标只按 mbcs 解，中文/UTF-16 路径读不到，
  卸载会留下开始菜单图标；现在同时解 UTF-16LE + mbcs。
- `boot/install.ps1` 写回 UTF-8 BOM，PowerShell 5.1 不再把中文 Say 解析坏。
- 全链路实测：
  - Gitee/站点 4.6.43 下载 200，5,059,955 B；
  - boot 安装 6 s，解压到 `forgeform-v4.6.43`；
  - 安装器展平后 `app.py` 存在，`app.build()` 通过，`tools/doctor.py` 11/11；
  - 4.6.42 → 4.6.43 自动更新 VERSION 变更；
  - 星枢 dry-run 识别引擎+模型，模型 SHA 匹配；
  - 卸载后安装目录/开始菜单快捷方式均消失。

## v4.6.43 — 笔记本硬件自适应

- 新增 `backend/laptop_profile.py` + `tools/laptop_tune.py`：
  - 6–8 / 8–12 / 12–16 / ≥20 GB 四档；
  - 自动写 `low_memory`、图片上限、3D octree、图片质量、HD 重绘；
  - 读取物理内存与 Windows 提交上限，提示页面文件 16 GB。
- `start-all.ps1` 的 ComfyUI `--reserve-vram` 改为按显存动态：
  <8 GB→1、8–12 GB→2、≥12 GB→4；单卡路径也带上预留。
- 文档 `docs/笔记本优化.md`：6 GB 卡 512/192、页面文件设置、串行显存原则。
- 本机 profile 实测：V100 32G → ≥20 GB 档（1024/512/高质量）；6 GB 模拟 → 512/192/low_memory。

## v4.6.42 — 纯 Python 骨骼/贴图接进铸想

- 能力台「骨骼绑定」的 `template` 档改为 **纯 Python**：`backend/rigging.bind_model`
  内部调 `tools/skeleton_skin.py`，不再启动 Blender；默认产出带
  `JOINTS_0/WEIGHTS_0/skins` 的 GLB。RigAnything 仍保留为显式可选档。
- 能力台「贴图」新增 **纯 Python 投影（秒级，预览）**：`tools/skeleton_texture`
  做三平面投影 + xatlas UV + 1024² 贴图，不依赖 ComfyUI。
- 大显存机器启动自愈时，图片默认质量从“标准”抬到“高质量”（低配机器保持标准）。
- 实测：方块 `template` 绑定 17 关节 1.7 s；马克杯纯 Python 投影输出 GLB 成功。

## v4.6.41 — 纯 Python 蒙皮（GLB skin + 挥手动画）

- 新增 `tools/skeleton_skin.py`：
  - 模板骨骼（humanoid / quadruped / axis）；
  - 每顶点最近两条骨段 + 反距离权重；
  - 写 `JOINTS_0` / `WEIGHTS_0` / `inverseBindMatrices` / `skins`；
  - `--wave` 给右手写 25° 挥手动画；
  - 不调用 Blender / RigAnything，只用 `trimesh` / `numpy` / `pygltflib`。
- 实测：方块 humanoid 17 关节 + wave；马克杯 80k 面 → 3 关节 skin，GLB 3 MB，
  `pygltflib` 可读、`trimesh` 可加载。
- 边界：模板骨架不是语义骨架，修长/趴伏姿态会偏；硬表面只有中轴骨。

## v4.6.40 — 骨骼线 + 投影贴图原型（不依赖第三方软件）

- 新增 `tools/skeleton_texture.py`：
  - 模板骨骼线（humanoid / quadruped / axis），导出为独立管状几何节点
    `skeleton_lines`，可在查看器单独开关；
  - 参考图三平面投影 → 顶点色 → `xatlas` UV 展开 → 烘 1024² 贴图 → GLB PBR 材质；
  - 不调用 Blender / ComfyUI / RigAnything。
- 实测：方块 12 面 → UV 贴图 + 2 段骨线；马克杯 1.51M 面抽到 80k → 47,086 顶点，
  UV 贴图 + 2 段轴线，GLB 可读。
- 边界：当前是**可视骨骼线 + 贴图**，还没写 `JOINTS_0/WEIGHTS_0`，不能直接驱动动画；
  这是下一步纯 Python 蒙皮。

## v4.6.39 — 白底贴边修复 + CLIP 前缀按段清理

- 白底合成：主体贴边不再一律“保留原图”，改为按 mask bbox 裁切 → 四周补 8% 白边 →
  自检四边均值 >246 才采纳；mask 不可靠/两团分离仍拒绝。原图保留为 `_original.png`。
  笔记本实测同批 5 主体×2 候选白底从 6/10 → 10/10，回放旧图修好 4/6。
- `ensure_view_clause` 补回构图：`whole subject visible with white margin`，
  避免主体撑满画面导致 mask 顶边。
- `fit_clip_budget` 的模板前缀改为按逗号段清理，视角句在前时也能去掉
  `a single 3d reference image of`，省 6 个词（43→37）。
- 测试：`test_prompt_safety` / `test_white_background_consistency` 35 条通过。

## v4.6.38 — ROI 区域修复原型 + 低配档自愈

- 新增 `tools/region_refine.py`：裁 ROI（12% 上下文）→ 放大重绘（保留长宽比）→
  羽化贴回 → 可选整体 3D；文档 `docs/区域修复.md`。
- 修配置档位：从 6 GB 笔记本迁移到 ≥12 GB 卡后，`runtime.low_memory=true` /
  `max_image_dimension=512` / `max_3d_octree=192` 会把出图和建模永久锁在低清。
  现在启动自愈为 1024 / 384–512 / `hd_redraw=on`，用户显式低配仍可保留。
- 实测（V100）：
  - 1024 图 + HD 重绘 20.2 s；
  - 3D 2mini 512：1,348,458 面，水密；
  - 两个 ROI 修复后再 3D 512：1,510,676 面，水密，但贴回处有轻微色差/接缝。
- 不做“每个 ROI 各自 3D 再拼”作为默认：各区域独立归一化，尺度和姿态对不上。

## v4.6.37 — 核心能力换方式实测 + 清理

- 实测路径（不只 pytest）：
  - LLM：`/v1/chat/completions` 非流式、流式、`/load`、`/unload`、`/metrics`；
  - 图片：`Pipeline.generate_images` 走 ComfyUI SDXL，512×512，真实产出 PNG；
  - 3D：`Pipeline.generate_3d` 走 hy3dgen 2mini，192 octree，真实产出 GLB；
  - 模型：`list/download/delete`（含 LLM 单项）；
  - 安装/卸载：Gitee 包下载、boot 解压、`tools/uninstall.py --yes`。
- 修：SDXL 偶发把“单只杯子”画成 2×2 拼图。负向词加入
  `collage, grid, split screen, contact sheet, multiple panels`；复测输出单只绿色马克杯。
- 删：`tools/xingshu_doctor.py` 与 `tools/xingshu.py capabilities` 功能重复，
  统一到后者；文档同步。
- 3D 实测：384,876 面 → 保留最大连通块 182,508 面，水密=是，质量闸通过。

## v4.6.36 — 默认 Gitee 下载 + 安装/卸载实测

- 更新与安装默认源改为 **Gitee**（`zyktspace/forgeform`）：
  - `tools/bootstrap.check_update` 先查 Gitee Release，返回 `source=gitee`；
  - `auto_update` 支持 Gitee zip，不再回落到 GitHub；
  - `boot/ff_boot.py` 的 `tag` 和 `install` 优先 Gitee 资产，GitHub/镜像只做兜底。
- 实测（本机）：
  - `check_update`：4.6.34 → 4.6.35，`source=gitee`；
  - `auto_update`：Gitee 下载并合并成功，VERSION=4.6.35；
  - `ff_boot.py tag` → `v4.6.35`；`install --tag v4.6.35` 从 Gitee 下载 4.8 MB，5 秒完成，解压出 app.py；
  - 从 Gitee 解压出的 4.6.35 跑 `tools/uninstall.py --yes`：收尾进程删除安装目录，8 秒后复查目录不存在，无残留；
  - Gitee Release 附件公开下载 HTTP 200，sha256 与机房一致。

## v4.6.35 — 卸载检查：先结束星枢内核再删目录

- 发现：`uninstall_finisher.py` 只结束 python/powershell/cmd，**没结束 `llama-server.exe`**；
  星枢模型加载时该进程占着 `runtime/llama-cuda`，卸载会删不净或留下 8091 孤儿。
- 修复：kill 列表加入 `llama-server.exe` / `llama-cli.exe`（仍只匹配命令行含安装目录的进程，
  不碰外部共享服务）；新增回归断言。
- 安装侧检查结论：
  - `tools/setup.py` 的 LLM 分支已改 `fetch_xingshu`（4.6.34）；
  - `boot/install.ps1` 仍只装代码/依赖，首次启动后还需跑 `python tools\fetch_xingshu.py`
    或 `auto_setup`（这是当前最大的安装缺口）；
  - 默认 Starter 已包含星枢引擎 + 2B + 图片 + 建模，不再下载 Ollama。
- 卸载侧其余：外部 ComfyUI / hy3dgen 目录不删（设计如此）；包级卸载 4.6.34 实测 `UNINSTALL_PACKAGE_OK`。

## v4.6.34 — 不用即卸 + 单模型管理

- 卸载策略：
  - 星枢语言模型默认空闲 **15 秒**卸载（原 300 秒）；
  - ComfyUI 空闲 **1 分钟**释放显存（原 10 分钟），轮询 15 秒；
  - 铸想直连出图/建模任务返回后 **8 秒**自动释放本进程模型（图片→`release_image_models`，
    3D→`release_3d_models`），不再等下一次任务。
- 模型管理扩展到语言模型：
  - `backend/model_manager` 的 `list_models/download/delete/switch/usable` 支持 `llm`；
  - UI「模型管理」下拉包含 `llm/qwen3.5-2b-q4_K_M`，可单独下载/删除/设为默认；
  - `/api/models/download` 与 `/api/models/{kind}/{key}` 支持单模型；
  - 新增 `python tools/xingshu.py models|download|delete`。
- 默认推荐仍包含整套：`auto_setup`/Starter 计划会带星枢引擎 + 2B + 图片 + 建模。
- `tools/setup.py` 的 LLM 分支也改走 `fetch_xingshu`，不再要求 Ollama。

## v4.6.33 — 星枢运行时：统一能力 / 模型目录 / 显存档本

- 新增 `backend/xingshu/`：
  - `catalog.py`：6–8 / 8–12 / 12–16 / ≥20 GB 四档矩阵、语言/图片/建模资产扫描、显存估算；
  - `vram.py`：跨进程账本 `runtime/xingshu-vram.json`，`lease/release/next_evict`；
  - `capabilities.py`：统一能力清单，合并 `firstrun` 的就绪状态。
- 星枢服务新增 `GET 8090/capabilities`：一次返回档位、言/图/形状态、模型清单和显存账本。
- `tools/ff_llm.py` 加载/卸载语言模型时写账本；`backend/pipeline.py` 出图/建模时
  release 对方、lease 自己（真正加载仍由铸想后端完成）。
- 新增 `tools/xingshu.py`：`capabilities` / `tier --all` / `vram`。
- 实测（V100 32G）：`/load` 后账本 `chat=1.79 GB`；`/unload` 立即回到 0；
  `/capabilities` 同时返回言/图/形，图未就绪、形就绪。
- 档位测试覆盖 6/8/10/12/14/16/24 GB：每档都含星枢引擎 + 图片 + 建模下载项，
  且没有 Ollama；单阶段最大预算均不超过该档显存。

## v4.6.32 — 星枢定位：语言 / 图片 / 建模的本地 AI 栈

- 明确星枢不是单聊天服务，而是铸想的本地 AI 运行时；新增 `docs/星枢-本地栈.md`：
  - 星枢·言（llama.cpp + GGUF，8090）
  - 星枢·图（铸想 ComfyUI / diffusers）
  - 星枢·形（铸想 hy3dgen / ComfyUI 3D）
  - 6–8 / 8–12 / 12–16 / ≥20 GB 笔记本档位与串行显存顺序。
- 新增 `tools/xingshu_doctor.py`：盘言/图/形三条能力、引擎/模型/服务、
  当前档位和建议顺序；`--json` 给前端/铸想读。
- 本机体检：言就绪（CUDA + 2B）、形就绪（2mini）、图待配置；
  这正说明“三条能力都在同一运行时下，但图/形仍由铸想后端提供”。

## v4.6.31 — 默认下载星枢，不再装 Ollama

- 新增 `tools/fetch_xingshu.py`：
  - `--engine-only` 调 `install_llama_gpu.ps1`（CUDA/Vulkan 自动选，镜像）；
  - `--model-only` 从 Ollama registry 的公开 GGUF blob **直取** 1.19 GB，
    不安装 Ollama 运行时；支持 Range 续传、大小/SHA256 校验；
  - 写 `agent.provider=openai` / `openai_url=127.0.0.1:8090/v1`，再 `/load` + 实测对话。
- `recommend` 默认下载项从 `ollama pull` 改为 `xingshu`：
  - framework：`tools/install_llama_gpu.ps1`
  - llm：`qwen3.5-2b-q4_K_M`（1.2 GB）
  - 已无对话端点时，`auto_setup` 先装星枢、再扫描，方案里不再出现 Ollama。
- `studio` 安装器同样走 `_install_prerequisites`/`_install_chat` 的星枢分支；
  `start-all.ps1` 只在 `provider=ollama` 的旧配置才启动 Ollama；
  `firstrun` 增加 8090 探测和「星枢 @ 8090」显示。
- 实测：`fetch_xingshu --model-only` 从 registry 下载 1.19 GB（约 2 MB/s），
  SHA256 与 blob digest 一致；加载后 0.16 s 回复「你好」。
- 默认方案（starter）实测列出的下载项：
  `framework/xingshu`（llama.cpp 引擎）+ `llm/xingshu`（2B GGUF），**没有 Ollama**。
- 测试：下载项/plan/安装器/续装 52 条通过；全量 pytest 见下。

### 测试

- 全量 pytest：**1154 passed / 5 skipped / 41 subtests**
- `verify.py --fast`：**152/152**

## v4.6.30 — 星枢引擎复测 + 未知模型拒绝

- 复测 V100 + CUDA + 2B（qwen3.5-2b-q4_K_M.gguf）：
  - `/load` 2.4 s，首问 0.128 s；
  - 短答 32 token 233 tok/s，中答 122 token 239 tok/s；
  - 2012 token 长提示：TTFT 1.54 s，prompt 处理 1306 tok/s；
  - 长生成 205 token 239 tok/s；512 上限实际 424 token，228.6 tok/s；
  - 20 次短问：p50 0.125 s，p95 0.18 s，最大 2.975 s（一次冷缓存抖动）；
  - 3 并发总墙钟 0.214 s；8 并发退化到 17.6 s（4 个 slot 同时跑时出现
    prompt eval 16.8 s 的异常长尾，单问随即恢复 0.06 s）——高并发不适合这台 V100；
  - unload 0.24–0.26 s，load 2.37–3.26 s；GPU 57 °C / 46 W。
- 修 `/load` 未知模型：原来会**静默加载第一个模型并返回 200**，现在返回 500
  `模型不存在`；空模型名仍自动选第一个。
- `tests/test_ff_llm.py` 增加未知模型拒绝用例，10/10 通过；全量 1152 passed。

## v4.6.29 — 星枢引擎安装 + 2B 实测修复

- `tools/install_llama_gpu.ps1`：自动选 CUDA（NVIDIA）/Vulkan；CUDA 用 `cuda-12.4` 资产；
  GitHub 直连失败时依次走 `gh-proxy.com` / `ghfast.top`；curl 加 `--ssl-no-revoke`；
  脚本改纯英文，避免 PowerShell 5.1 按 GBK 读 UTF-8 中文导致 ParserError。
- `tools/ff_llm.py`：
  - `_pick_device` 只认 `CUDA*/Vulkan*/Metal*/ROCm*` 设备行，跳过帮助文本
    `Available devices:`；V100 实测正确选 `CUDA0`（之前把帮助文本当设备名，`--device` 直接报错）。
  - 流式请求补 `stream_options.include_usage`，`/metrics` 的 `completion_tokens` 不再恒为 0。
  - `/load` 重置计数器，`tok_per_s` 不再被空闲时间稀释。
- 本机实测（V100 32G / qwen3.5-2b-q4_K_M.gguf）：
  - 首次冷启 `/load` 39.3 s（CUDA 初始化 + 磁盘冷读），之后 unload→load 2.1–2.7 s；
  - 首问 0.1–0.2 s；warm 53 token / 0.28 s（约 190 tok/s），28 token / 0.16 s；
  - 流式 TTFT 0.08 s，126 字 / 0.37 s；
  - `/unload` 0.22 s，显存 2793→1075 MiB（释放约 1.7 GB）。
- 引擎和 gguf 不进安装包：`runtime/llama-cuda` 约 377 MB、`models/llm/*.gguf` 1.19 GB。

## v4.6.28 — 合并星枢 39 文件补丁（rebase 到 4.6.27）

笔记本补丁包 `forgeform-patch-20261210.zip` 已到信箱并合入。不是整文件覆盖，是按
4.6.22 基线 diff 后 rebase 到 4.6.27，保留 4.6.23–27 已有的修复：

- 新增 `tools/ff_llm.py`（星枢服务：llama.cpp OpenAI 兼容、`/load`、`/unload`、`/metrics`）、
  `install_llama_gpu.ps1`、启动脚本、`backend/reference_qc.py`。
- `provider=openai` 默认；无引擎/gguf 自动回退 Ollama；星枢可自己拉起。
- 对话需求兜底：短名词也记需求；模型改写丢主体时回退原文。
- CLIP 预算重写：白底/光照固定在窗口内；3/4 视角；3D 提交内存闸（<7→256、<5.5→192、<4.2 拒绝）。
- 3D `max_3d_octree` 192→384；VRAM 档 <8 GB→384、8–12 GB→512。
- 卸载三处：finisher 先复制、收尾进程 cwd 在临时目录、`%TEMP%` 脚本跳过外部路径校验。
- UI：侧栏「对话 · 星枢 XingShu」、图标、按钮 GPU 忙提示。

引擎和 gguf 不进安装包：新装无 `runtime/llama*` 或 `models/llm/*.gguf` 时，
星枢不可用会回退 Ollama，不会转圈。

### 测试

- 全量 pytest：**1151 passed / 5 skipped / 41 subtests**
- `tools/verify.py --fast`：**152/152**
- `app.build()`：通过

## v4.6.27 — 推理服务更名：紫枢 → 星枢

本地推理服务（代码代号 `ff-llm`）中文名从 **紫枢** 改为 **星枢**：

- 星：站点 nova 的星光/紫色品牌；枢：枢机、枢纽，仍有“核心”含义。
- 代码名 `ff-llm`、环境变量 `FF_LLM_*`、`provider=openai` 取值全部不变，只改展示名。
- 已同步代码注释、日志、测试与文档；等笔记本重传 39 文件补丁后，UI/图标/文档也按星枢落地。

## v4.6.26 — 星枢汇总里的其余可落地修补：CLIP 白底、3/4 视角、3D 提交内存闸

星枢补丁包（39 文件）在信箱上传失败（404），但报告里的三项代码级修补可以先落地：

- **CLIP 77 token 预算**：长提示词原来 85 词，`pure white background` 落在第 78 个词，
  会被文本编码器截掉。现在压到 48 词主体 + 5 词白底后缀（实测 58 词、白底第 51 词），
  并去掉 `a single realistic 3d reference image of …` 模板前缀。
- **3/4 视角**：图生 3D 正面平视会只建半片（齿轮→半圆饼）。现在组词时确定性加
  `three-quarter view from slightly above`，已有侧面/3/4 描述则不重复。
- **3D 提交内存闸**：新增 `_commit_free_gb()` / `_octree_cap_by_commit()`：
  < 7 GB → 256、< 5.5 GB → 192；< 4.2 GB 直接返回可读错误，避免原生层 0xC0000005。

仍缺（需要补丁包本体）：`tools/ff_llm.py`、`backend/reference_qc.py`、引擎安装脚本、
星枢图标/文档、`/metrics` 流式计数、UI 星枢命名。等笔记本重传后再接。

### 测试

- 新增 CLIP 预算、3/4 视角、commit 分档测试；全量 pytest、`verify.py --fast` 通过。

## v4.6.25 — provider=openai 接线：星枢/任意 OpenAI 兼容服务可用

之前 `agent.provider=openai` 在 `_call_ollama` / `_stream_model` 里没有分支，
会静默落回 Ollama：配置改了、日志看着正常，实际没走新服务。本版把这条链路补齐：

- `_remote_cfg()` 支持 `agent.openai_url` / `agent.openai_model`，
  环境变量 `FF_LLM_URL` / `FF_LLM_MODEL` 可覆盖，默认 `127.0.0.1:8090/v1`。
- 非流式、流式、`provider_available()`、`is_ready()`、`warm_up()` 全部接 OpenAI 路由；
  服务不在/没模型时仍回退 Ollama，不会转圈。
- `/load` / `/unload` / `/metrics` 按服务根路径处理（`base_url` 常带 `/v1`）。
- `max_tokens` 默认 4096：Qwen3.5 这类思考模型会先烧 reasoning，
  1200 会在正文前耗尽，表现为流式一直空、最后回落 Ollama。
- 新增 `tests/test_openai_provider.py` 4 条；全量 1117 passed / 4 skipped。

> 星枢（ff-llm）本体不在本仓库：笔记本的 39 文件补丁在信箱上传失败（404）。
> 本版只保证铸想这一侧的 OpenAI 接线；服务/引擎/gguf 到位后可直接接。

## v4.6.24 — 开箱修复：3D 路由、医生误判、Ollama 启动、更新走站点

### `backend.mode=comfyui` 不再对 `hunyuan_mini` 报 `Unknown 3D model:`

`hunyuan_mini` 是 `hy3dgen` 直连模型（配置里是 `path`，没有 ComfyUI 的 `name`）。
`comfyui` 模式直接拿 `ComfyUIClient`，`_build_3d_workflow` 匹配不到名字就抛错；
只有 `auto` 能跑。现在 `comfyui` 模式也套一层 `HybridBackend`：带 `path` 的模型
路由到直连，其余仍走 ComfyUI，用户显式选 comfyui 也能建模。

### `doctor` 不再把“占位符”误判成“ComfyUI 没配置”

config 里 `paths.comfyui` 还是 `${COMFYUI_DIR}` 时，先探 8188 `/system_stats`；
服务活着就返回 ok，并提示把实际目录写进配置，不再给新手一个假红叉。

### `start-all.ps1` 负责拉起 Ollama

铸想对话依赖 Ollama，但脚本原来把 Ollama 标成 optional，服务不在时
`on_submit` 只会回“本机没有可用的对话模型”。现在 11434 不在就
`ollama serve`（`OLLAMA_MODELS=<repo>/models/ollama`），最多等 30 秒。

### 更新检查/自动更新回退到 zykt.space

GitHub Release 发不出去时，`check_update()` 会读
`https://zykt.space/downloads/forgeform-latest.json`；站点版本更新就返回站点 tar，
`auto_update()` 直接下载站点 tar 并走原 updater（保留 config/models/输出）。

### 其他

- `hunyuan_mini` 补 `name: Hunyuan3D 2 Mini`，界面不再显示裸 key。
- 卸载两处顺序 bug 与外部路径校验修复并入本版（详见 v4.6.23 补充）。
- 回归：全量 pytest、`verify.py --fast`、隔离卸载包级测试。

## v4.6.23 — 本地驱动 Agent：装 / 修 / 用都能被调用

之前 Agent 只能读界面状态和可选项；安装、修复、改配置、升级都要人手动跑脚本，出问题也没法自己验证。这一版把「驱动」做成铸想自己的能力。

### 新增 `tools/forgeform_agent.py`

只接受固定子命令，每个命令输出**一个 JSON**（过程日志走 stderr），供本机 Agent / MCP / ZYKT Agent Pro 解析：

| 子命令 | 作用 | 安全门 |
|---|---|---|
| `status` | 版本、7860/7861 端口、venv、Agent token | 只读 |
| `doctor` | `doctor.py --json` 11 项 + `capability_doctor.py` 5 项 | 只读，约 10 s |
| `setup` | 一键装齐：默认只出计划 | 真装必须 `--confirm` |
| `update` | 检查更新：默认只检查 | 自动更新必须 `--auto --confirm` |
| `repair` | ComfyUI / GPU / 队列 / 日志自愈 | 有副作用 |
| `verify` | `tools/verify.py --fast` | 只读守门 |
| `launch` | 启动创作空间并等 7860 | 会起进程 |
| `config get/set` | 读/改 `config.json`，自动备份 | 密钥不可写、不回显 |

### 安全边界

- 不接受任意 shell；参数只有枚举/布尔/路径，命令写死在驱动里。
- `setup` 默认 dry-run；`update` 默认 check-only；两者都必须显式 `confirm` 才动磁盘。
- `config` 写前备份 `config.json.bak-agent-<时间>`；含 `key/token/secret/password` 的字段一律拒写，读时返回 `***`。
- 与 Agent 通道一致：真实结果才返回 `ok`，缺依赖/未启动直接给原因。

### 实测（2026-12-08，本机 V100）

| 项 | 结果 |
|---|---|
| `doctor` | 9.6 s：11 项检查，1 项失败（ComfyUI 配置是占位符），5 项能力 1 就绪 / 2 部分 / 2 缺依赖 |
| `update` | 6.8–18.9 s：当前 4.6.21，发现 4.6.22 |
| `setup`（dry-run） | 3.3 s：本机已能出图/建模，不需要再装 |
| `verify --fast` | **152/152 passed** |
| `config set/get` | 1.0 → 0.2 → 恢复，自动备份已生成 |
| Agent 真对话 | 2 步（doctor + update）给出准确缺口与版本结论 |

### 测试

- 新增 `tests/test_forgeform_agent.py`：status 形状、密钥脱敏、混合日志取最大 JSON、真装必须 confirm、dry-run 标志。
- `python -c "import app; app.build()"` → BUILD_OK。
- `tools/verify.py --fast` → 152/152。
- `tools/gen_agent_skills.py --check` → 11 files OK。
- 全量 pytest：**1113 passed / 4 skipped / 41 subtests**（251 s）。

### 补充（2026-12-09）：端到端卸载检测修掉两处顺序 bug

- `uninstall_full` 先 `rmtree` 安装目录、后复制 `uninstall_finisher.py`，脚本被自己删掉，
  被占用的文件没有收尾进程 → 残留到重启。现在**先复制收尾脚本，再删目录**。
- `purge('all')` 对 `%TEMP%` 里的收尾脚本、`%LOCALAPPDATA%\\ForgeForm` 也调
  `_check_delete`，这些本来就在安装目录外，一抛 `ValueError` 整个 purge 提前中断。
  现在只校验安装目录内的路径，外部路径由 `uninstall_full` 单独处理。
- 隔离端到端实测：worker 退出后 finisher 删净安装目录；`LOCALAPPDATA\\ForgeForm`
  一并删除；同级的 `OtherApp` 与安装目录外文件原样保留；12 条卸载回归全过。

## v4.6.22 — 修好「更新器永远更新不了」（DNS 兜底 handler 自己炸掉）

现场：本机安装副本 4.6.16 上跑 `tools/bootstrap.py --auto-update` 必然失败：

```
File "tools/network_route.py", line 87, in https_open
    context=self._context, check_hostname=self._check_hostname)
AttributeError: '_FallbackHTTPSHandler' object has no attribute '_check_hostname'
```

`_FallbackHTTPSHandler.https_open` 把 `check_hostname` 交给 `do_open`，而 `do_open`
会把它原样转成 `HTTPSConnection` 的构造参数 —— 连接对象不认这个参数。更糟的是
`_check_hostname` 常常是 `None`，于是**两个方向都会炸**。这一路是「系统 DNS 解析失败 →
换一个已验证 IP 重试」的兜底，恰恰在网络最容易出问题的机器上才走到，一旦走到就是
100% 失败：更新器、模型下载、安装器全卡在同一行。

为什么平时测不出来：网络正常时 `urlopen()` 第一次就成功，**根本不会构造这个 handler**。

修法：`https_open` 只传 `context`（证书校验与 SNI 仍按原主机名，`_FallbackConnection`
没动）。新增 `tests/test_network_route_handler.py` 两条：按失败的调用点直接构造 handler
验证参数、并锁死「兜底不能关证书校验」。

附带说明：`--check-only` 用的是网页重定向探测，不走包内下载器，所以它能通过而
真正的更新会失败 —— 排查时不要拿 `--check-only` 当"更新器健康"的证据。

## v4.6.21 — 一键卸载不再必定 500；6 GB 笔记本对话模型从 2B 提到 4B

### P0：点「一键卸载」→ 500，一个文件都不删

`make_server.do_POST` 解析完请求体后变量叫 `data`，而 `/api/uninstall` 分支写的是
`post_data` → `NameError`。因为 `lambda: studio.uninstall_full(post_data)` 是**延迟求值**，
异常发生在 `start_job` 的工作线程里：Studio 回 500，卸载从未开始。

为什么一直没被测出来：`test_uninstall.py` 测的都是 `uninstall_full` 本身，**从不经过路由**。
新增 `tests/test_uninstall_route.py`：真起一个 Studio HTTP 服务、真打这个路由，
并加一条 AST 护栏（`do_POST` 里任何「加载但从未赋值」的名字直接判红）。
反向验证过：把 bug 放回去，两条都变红。

### 6 GB 笔记本：对话模型被「整机内存阈值」永久锁在 2B

笔记本（RTX 3060 Laptop 6 GB / 15.8 GB 内存）上同一句「魔法书」连跑三次，
给出三种计划 —— 只回话 / 直接生成 3D / 记录需求。弱 2B 是直接诱因之一。

`pick_llm()` 的三处问题：

- `if ram_gb < 20: return 2B` —— 按**整机内存**判档，15.8 GB 的机器永远 2B，
  哪怕显存放得下 4B。改成**统一按显存选档、内存只做可行性闸**（权重 + 8 GB 开销）。
- 4B 的最低显存两处打架：`_LLM_TIERS` 写 8 GB、`_LLM_CHOICES` 标 6 GB。
  6 GB 卡于是「清单说能装、选型器给 2B」。现在最低显存统一 5 GB，并加测试禁止两处再分叉。
- 体积按参数量估（2.0 / 3.4 / 6.6 GB），和 ollama.com 实测差最多 0.6 GB。
  改成实测值：**2b 1.9 GB / 4b 4.0 GB / 9b 7.6 GB**（模型权重 + 视觉投影器）。

结果：`pick_llm(6, 15.8)` → `qwen3.5:4b-q4_K_M`。顺带把「qwen3.5 没有 7B 档」写进注释 ——
7B 级对应的是 9b（7.6 GB），6 GB 显存装不下，4B 才是这张卡的最高一档。

小内存仍然保守：内存 < 12 GB 降到 2B，< 10 GB 降到 0.8B，有测试锁住。

## v4.6.20 — 一键卸载重做（真删干净）

以前"一键卸载"跑完，机器上还留着这些东西。逐项查出来并修掉：

| 残留 | 情况 |
|---|---|
| `.desktop-venv` | 桌面窗口那套依赖，**清单里没有、也从没被删** |
| `config.json.bak` / `.bak_xxx` / `.bak-strata` | 只删了 `config.json`，备份全留着 |
| `.secrets` / `.env` | 里面是 API 密钥 —— 卸载后还能被读出来 |
| 注册表「应用和功能」条目 | 完全没清，卸载后列表里留着一条点不动的铸想 |
| Ollama 服务 | 只删模型不停服务，留一个占 11434 的空壳后台进程 |

另外四个 bug：

- **谎报成功**：`uninstall_full` 无论结果如何都回"已完全卸载"，实测有残留也这么报。
  现在**逐项复查**，把没删掉的列出来，`ok` 也随之变 false。
- **自己不死**：让 Studio 退出的代码写在 `return` **之后**，永远执行不到 ——
  卸载完窗口还在。抽成 `_die_soon()` 并在返回前调用。
- **误删别人的图标**：快捷方式原来按**名字**匹配，实测把 `ZYKT Agent Pro.lnk`
  （指向 ZYKT v2 的 exe）也算成铸想的。现在只删**指向本安装目录**的。
- **清单重复**：`models` 和 `models_dir` 是同一目录，大小被算两遍。

命令行 `tools/uninstall.py` 原来**只打印预览、一个文件都不删**，与界面行为不一致。
现在和界面走同一套逻辑：默认预览，`--yes` 才真删，`--keep-data` / `--ollama` 可选。

验证方式：在 `%TEMP%` 沙箱里造一个假安装，真跑一遍卸载 —— 清单齐全、
无重复、安装目录删净、外部模型目录未受影响。

测试 1098 passed / 3 skipped；产品守卫 152/152。

## v4.6.19 — 出图模型横评 + 对话区滚动 + 上下文

### 出图模型：测了三个，数据说话
同一批提示词、同一白底闸判据、每模型 6 张（512–1024²，标准档）：

| 模型 | 可用率 | 中位耗时 | sharpness |
|---|---|---|---|
| **z_image（默认）** | 6/6 | 48.9 s | 192.5 |
| **sdxl（新增）** | 6/6 | **37.0 s** | **202.1** |
| flux | 6/6 | **164.0 s** | **19.5** |

- **z_image 继续当默认**：结构最准。「六角法兰联轴器」这种工业件，
  中心螺纹孔 + 六个螺栓孔全对，还有真实加工纹理。
- **新增 SDXL**：单文件 6.46 GB、不需要单独文本编码器 —— **6 GB 显存的机器
  最现实的升级路径**（z_image 要 11.3 GB 权重）。已进模型列表可直接选。
- **flux 退出回退链**：比另两个慢 3–4 倍，细节还明显更糊（sharpness 19.5 vs 192/202）。
- 预览默认一次 **3 张**（SD 系模型约 1/3 的图会画错，多给几张让人挑）。

### 对话区全尺寸可滚动
之前两个 CSS 文件里十几处 `#chatbox` 高度规则互相 `!important` 覆盖，
最后落成"固定高度 + overflow:visible"——**对话区根本不能自己滚**，页面被撑到 3670px。
现在：对话区固定高度自己滚、新消息自动到底，其余区块跟页面滚。改高度只改一处。

顺带记两个坑：`scroll-behavior:smooth` 是异步的（脚本读 scrollTop 永远是 0）；
Gradio 的滚动位置要延后两帧才读得到。

### 单对话上下文
`recent_turns()` 原来只看最后 6 条（≈3 轮）、每条截 120 字，而且把
「图片生成完毕 / 正在建模 / 已选中图 B」这些流程气泡也当对话 —— 真正的交流被挤没了。
现在过滤流程噪音、窗口扩大到 12 条、用户话留 200 字；对话全是噪音时回退用需求原文。

测试 1090 passed / 3 skipped；产品守卫 152/152。

## v4.6.18 — 下载源实测选速 + c10.dll 真因

### 下载：不再假设"国内镜像一定快"
同一台机器、同一个 `torch-2.14.1+cu126` 轮子，各测 2 次：

| 源 | 实测速度 | 2.48 GB 耗时 |
|---|---|---|
| download.pytorch.org | **53–55 MB/s** | **46 秒** |
| mirror.sjtu.edu.cn | 14–39 MB/s | 1–3 分钟 |
| mirrors.aliyun.com | **0.28 MB/s** | **148 分钟** |

原来写死"先阿里云"，结果 2.48 GB 要等 2.5 小时 —— 用户体感就是"下载一直是
大问题"。现在改成**并行各拉一小段测速（4 MB / 最多 4 秒）再决定**，测完按快慢
逐个降级；测不出来才退回固定顺序。实测走新逻辑：`official 9.3 MB/s` 选中后
真实下载 **53.6 MB/s，2.48 GB 约 0.8 分钟**。

配套修的两处：
- 官方源是 **PEP 503 索引**（轮子清单在 `{tag}/torch/` 子页），旧代码只认阿里云的
  扁平目录页 → 最快的源永远 `pick` 不到。现在两种格式都认。
- 某档失败后不再直接跳官方源，而是**源内互兜底 + 换 tag**。

### c10.dll / WinError 1114：真因是驱动带不动这个轮子
现场：装完 torch 报 `[WinError 1114] 动态链接库(DLL)初始化例程失败 … c10.dll`，
安装器走"重新安装 PyTorch"，又装回同一个 cu126，再失败 —— 用户永远走不出来。

根因不是装坏了：cu126 轮子要 CUDA 12.6 运行时，老驱动的 `nvcuda.dll` 给不了。
现在：
- 按 `nvidia-smi` 的 CUDA 版本**过滤/排序** tag（驱动 12.1 只装 cu121/cu118）；
- 自愈时先判"版本不匹配"，**换匹配的档重装**，而不是无脑重装同一个；
- 首页提示条直接说清原因与该换到哪一档，不再只提示"检查 VC++ 运行库"。

测试 1078 passed / 3 skipped；产品守卫 152/152。

## v4.6.17 — 修好"点了没反应"

这个版本修的是一条让**所有按钮都失效**的问题。

- **P0：每个按钮点了都没反应**。gradio 5.50 的 `gr.Model3D` / `gr.File` 不支持
  `gr.update()`，而界面更新恒传 `gr.update(visible=…)`，于是发送 / 生成图片 /
  生成 3D / 换模型 / 导出 STL / 新建 / 上传参考图**全部**在返回阶段报错：
  服务端不记日志、页面只是没反应（实测 16 个返回值只到第 8 个就断）。
  现在这两个组件只接收文件路径或空值。新增 `tests/test_ui_outputs_serialize.py`，
  直接调用 gradio 自己的输出处理逻辑，防止同类问题再混进来。
- **首页常亮"还差：出图模型"**：配置里 ComfyUI 目录是占位写法（`${COMFYUI_DIR}`），
  检查时没展开就直接判为"没有模型"。模型明明装好了也被引导去重装。
- **`/healthz` 一直 ok=false**：3D 兼容性检查只看权重文件里的旧参数名，
  不看 ComfyUI 侧是否已经补了改名补丁，补好了也照样报"运行时不兼容"。
  另外该接口补上了 `charset=utf-8`，中文不再乱码。
- **兜底提示词**：词表里两个形近字（「早桥」「橱枱」）永远匹配不到用户输入，
  改为「拱桥」「橱柜」；命中已知角色时补回用户写的衣物/配色/配件
  （原来「红色马甲的小黄人」「戴眼镜」在扩写超时时会整个丢掉）。
- 新增 `tools/probe_e2e.py`：一条命令真跑 需求→出图→建模→STL。

本机实测（V100 32G）：出图 16.7 s；建模 47.5 s / 461,768 面 / 8.1 MB；
STL 13.4 s / watertight=True / 包围盒 55.8×77.7×80.0 mm。
测试 1046 passed / 3 skipped，产品守卫 152/152。

## v4.0.3 — 更新对话模型选择

- 修复 0.8B 推荐标签失效，更新 Qwen 3.5 模型大小，并按内存与显存限制推荐。
- 16 GB 内存与 6 GB 显存默认使用 Qwen 3.5 2B；4B 为可选方案。
- 增加 Qwen 3.8 27B 大模型选项，资源充足时推荐，仍需在本机验证。

## v4.0.2 — 低显存白底与下载续传

- 增加 CPU 轻量主体分离模型的校验下载，安装时准备；已有安装缺失时后台尝试准备，保留原图。
- 检测主体触碰画面边缘时保留原图并提示重新生成，避免将截断结果当作可靠白底。
- 修复 PyTorch 已完成的缓存被误判为大小不符；改善大文件下载和等待时的进度输出。
- 加入 SSD-1B 实验方案、按设备记录耗时及创作界面和推理资源管理改进；实验模型需在目标设备实测。

## v4.0.2 — 3D 加载前先算提交内存，不再报 0xC0000005

- 现场（验证环境）：job object 把进程提交内存限到 12 GB，hy3dgen 加载 3.56 GB 权重时
  原生分配失败 → 访问违例（日志里没有任何 traceback）。
- 新增 `backend/memory_guard.py`：用 `GlobalMemoryStatusEx` 读系统上限、
  `QueryInformationJobObject` 读 **job 限制**（这一项之前完全看不到），取两者更紧的那个。
- 3D 加载前先按权重体积估算需求（约 1.8× + 1.2 GB，2mini 的 3.56 GB → 7.6 GB），
  不够就报一句人能看懂的错（含上限/可用/建议），而不是等原生层崩掉；量不到就放行。
- 提示词：结构约束改成不带逗号的单句（下游清洗器会按逗号切段截断），
  动物/人物追加 `visible ears eyes legs and tail`；模型只吐 1–2 个词的垃圾输出直接判失败。

## v4.0.1 — Hunyuan3D 安装不再报退出码 1

- 旧写法 `pip install <Hunyuan3D-2.zip>` 会把包里所有 `install_requires` 一起拖下来，
  包括 `rembg` / `onnxruntime` / `gradio` / `fastapi` 这些**建模用不到**的东西；它们在新版 Python 上
  经常没有预编译轮子，一进入源码编译就是 `exit code 1`。
- 现在分两步：先 `--no-deps` 装 hy3dgen 本体（gh-proxy → GitHub 直连两个源依次试），
  再装一份**建模真正需要**的依赖（omegaconf/einops/pygltflib/opencv/pymeshlab/xatlas/ninja/pybind11），
  优先 `--only-binary=:all:`；某个依赖没有对应 Python 版本的预编译包时，
  自动只装建模必需部分并说明（pymeshlab/xatlas 可后补），不再让整个安装失败。
- 两个源都失败时报错会带上具体原因（哪个域名、什么错）。

## v4.0.0 — 双端循环成型：能装、能跑、能看见

3.47 这一线是"把产品从能演示推进到能日常用"，4.0 作为它的收口版本：

**装得起来**
- PyTorch 走国内 pytorch-wheels 镜像并按 tag 回退（cu126→cu124→cu121→cu118），
  官方源先 3 秒 TCP 探测；`python -m backend.torch_install --check` 一条命令诊断。
- 启动器/更新器不再被 GBK 输出打断（所有读外部进程的 `text=True` 补 `errors=replace`）。

**跑得动**
- 模型驻留：显存够就并存、不够按 LRU 卸，低内存模式只留最近一个。
- 出图前真正释放 Ollama 显存（`provider != strata` 不再直接 return），笔记本实测腾出 ~1.6 GB。
- 低配设备默认不做高清重绘（1024×37 步在 6 GB 机上会打满虚拟内存、单步 47 秒）。

**看得懂**
- 创作区分五步流程轨（需求→出图→选图→建模→导出）+ 下一步提示；建模/导出后不再是死路。
- 顶部实时显卡读数（利用率/显存/温度/功率/核心频率）；画质与模型常驻可见。

**修得准**
- 提示词不再把"简洁"翻成 sleek/minimalist：清理链接上，只加正面结构约束；
  负向词与用户要求冲突时自动让路（两只猫、三头、不要翅膀）。
- 3D 后处理：按截面面积/局部鼓包/平底三判据切底座，薄底座也能回正居中落地；
  归一化幂等，不会重复切、会留 .orig 备份。
- 新模型自动入库：插件目录里的 ssd1b/flux2klein4b/trellis2/trellis2_gguf 会补进配置候选。

## v3.47.29 — 合入笔记本修复（#70/#71）

- **并入笔记本 `prompt_enhance.py`**：`requests_multiple_subjects` / `recognizable_structure` / `_STRUCTURE_HINTS`，
  修掉“点生成图片报 ImportError”（74 行新增）；并补上负向词与用户要求的冲突处理：
  要两只猫不再压 `multiple objects`、要三头/三腿不再压对应词、“不要翅膀”会写进负向。
- **并入笔记本 `resource_policy.py`**：`runtime.keep_models=false` 也视为允许释放共享对话服务。
- **pipeline 真正释放 Ollama 显存**（笔记本 #71 修复 4）：
  旧代码 `provider != strata` 就整段 return，provider=ollama 的机器永远不释放；
  现在 ollama 也走“等回答结束 → `ollama_stop()`”，并用模块级标记保证一次生成只卸一次；
  `generate_images` 开头也会调用（之前只有生成 3D 调）。笔记本实测：腾出 ~1.6 GB。
- 未合入（下一轮）：`describer` 的角色锚定 ROLE_PROMPT、conversation 的
  `_hd_target_resolution`（现由 `pipeline.hd_redraw_policy` 提前拦截）、startup 的 direct 模式提示。

## v3.47.28 — 提示词不再把“简洁”翻成“去细节”

- 笔记本 #61 A/B 实测：同一 SD1.5、只换提示词，从“抽象曲面雕塑”变成“真实猫”。
  根因是扩写把“简洁”写成 sleek / minimalist / clean lines /
  no realistic skin or pores / smooth brushed metal surfaces。
- `_remove_unrequested_abstraction` / `_ensure_subject_framing` 写了但**从来没被调用**（死代码）；
  现在接在 `enhance_image_prompt` 的清理链上，并把“去细节词”从整句匹配改成“只要分句里带就删”。
- 新增正面结构约束：“clearly readable silhouette, solid one-piece geometry,
  single object centered in frame”；动物/人物再加“visible head, ears, eyes, legs, tail”。
  实测过 40+ 个负面词会抢 CLIP 预算、反而画崩，所以只加正面约束。
- 建模归一化：底面占比阈值从 10% 降到 1%，但要求又平又薄
  （z 跨度 ≤ 总高 2%）—— 薄底座能回正，球体不会被误转。

## v3.47.27 — 低配设备默认不做高清重绘

- 用户明确要求：低显存/低内存设备默认不开高清重绘。
  实测（RTX 3060 Laptop 6 GB / 15.8 GB）：1024²、37 步、denoise 0.5 把虚拟内存打到 30.1/30.4 GB，
  一步 47 秒，整体近 2 小时，用户看到的是“假死”。
- 新增 `pipeline.hd_redraw_policy()`：`runtime.low_memory` 或内存 <24 GB 或显存 <8 GB → 跳过，
  日志写“跳过高清重绘（低配）”，直接用已选候选图建模；
  配置可强制：`stages.image.hd_redraw = on | off | auto`（默认 auto）。
- 高清重绘被跳过时的提示改成“未做高清重绘（低配默认跳过或失败）”，不再误报“失败”。

## v3.47.26 — 新模型自动入库

- 插件目录里已有的模型（`ssd1b`、`flux2klein4b`、`trellis2`、`trellis2_gguf`）以前只存在于 YAML，而界面下拉是从 `config.json` 读的 —— 所以用户根本选不到它们。
  现在 `config_heal` 启动时把插件目录里的模型补进 `models.image` / `models.3d`（只补条目，不改 `stages.*.default_model`）。
- 测试：新增“插件里的模型必须出现在配置候选里”。

## v3.47.25 — PyTorch 安装修复（重发）

与 v3.47.24 内容相同，为避开已被占用的 tag 重发一次：cu126→cu124→cu121→cu118 依次回退、官方源 3 秒 TCP 探测、`python -m backend.torch_install --check` 诊断、torch 下载空闲阈值 900s。

## v3.47.24 — 会话隔离与生成入口

- 对话和生成处理使用当前会话的项目状态，避免多个窗口或对话切换时共享当前项目。
- 生成图片、生成 3D 按钮始终可见并紧靠输入区；缺少需求或图片时显示下一步提示。
- 增加交错会话与按钮的回归测试。

## v3.47.24 — PyTorch 安装不再卡住

- 上一版只试 `cu126`：镜像缺该 tag / 缺某个解释器的轮子时，直接跳 `download.pytorch.org`，而国内那条经常 0 字节挂十分钟。
  现在依次尝试 `cu126 → cu124 → cu121 → cu118`，任一命中就用镜像装。
- 回退官方源前先做 **3 秒 TCP 探测**：连不上就直接报错并给出可执行结论（而不是让用户对着进度条等十分钟）。
- 新增 `python -m backend.torch_install --check`：输出解释器 cp 标签、四个 tag 各自能不能装、官方源可达性。
- torch 下载的空闲看门狗 180s → 900s（慢网下 2.5 GB 轮子被当成卡死），且下载工具每 10 秒打一行已下载字节。

## v3.47.23 — 创作区交互审计修正

- 流程轨（需求→出图→选图→建模→导出）随状态点亮，首屏就能看到下一步该点什么。
- 堆死路：建模完成、导出 STL 后原本按钮全藏，现在保留 再来一版/按描述改图/重新建模；出图后也能“再来一版”。
- 首屏减负：装饰性标题块 110px → 一行，重复的欢迎 hero 置空；画质与模型默认展开。
- 按钮改名：「继续细化」→「补充要求」、「修改图片」→「按描述改图」，不再和生成动作混淆。
- 顺带修复启动器/更新器被 GBK 输出打断（所有 text=True 补 errors=replace）。

## v3.47.21 — 创作区交互：把"现在第几步、下一步点哪"说清楚

真实工作流是 **需求 → 出图 → 选图 → 建模 → 导出**，但界面上原来只有标题旁三个静态字
（01 对话 / 02 出图 / 03 建模），既不跟随状态，也不告诉用户"接下来该做什么"。

- **流程轨**（`ui/workflow_rail.py`）：五步随状态点亮（已完成打 ✓），当前步高亮，
  下面一句"下一步"提示；布防自动建模时额外提示"点『生成 3D』立即开始，说一句话即取消"。
  它和环形进度条共用原来的输出位，不动 14 个 UI 输出的契约。
- **位置前移**：流程轨 + 进度从对话底部挪到创作区顶部（原来排在 3D 查看器和设置面板之后，
  首屏根本看不到）；标题旁的静态步骤字删掉，避免重复。
- **首屏示例**：输入框下加三个可点示例（不锈钢书签 / 小夜灯 / 可折叠手机支架），
  点击只填输入框、不直接发送，用户还能改。
- **视觉层级**：主 CTA（生成图片 / 生成 3D / 导出 STL）加渐变与阴影，次要按钮收敛；
  硬件读数条压成一行状态；窄屏（<720px）隐藏硬件条、流程轨只留步骤点。

## v3.47.20 — 创作入口与对话意图

- 在输入框旁直接添加图片，将生成 3D 放到创作操作区；调整对话高度以适配笔记本首屏。
- 区分新作品描述和针对当前模型的操作，避免新需求误触旧模型的骨骼或贴图处理。

## v3.47.19 — 作品库与主题修复

- 重做作品库：图片以缩略图展示，3D 模型卡片可直接预览并分页浏览。
- 二级面板统一样式，明暗主题同步至创作空间与作品库。
- 硬件监控静默刷新，避免周期性显示加载状态；产物删除使用应用内确认。

## v3.47.18 — 修复删除对话

- 删除对话改为应用内确认，兼容桌面窗口；删除后刷新历史并切换到新对话。
- 保留生成的图片与模型，增加相关回归测试。

## v3.47.17 — 创作空间可读性与布局

- 创作区使用更宽的对话布局，项目详情按需展开。
- 调整明暗主题对比度，移除不必要的阴影，修复浅色主题硬件文字不清晰。
- 主导航采用统一线条图标，精简创作按钮前的装饰符号。

## v3.47.16 — 作品库、安装位置与硬件状态

- 主窗口左侧加入独立作品库入口，创作空间不再并排显示作品库。
- 交互式安装支持选择安装文件夹，并检查目标磁盘的可用空间。
- NVIDIA 指标逐项容错，功耗或时钟不可用时仍显示显存与温度。
- 处理失效的默认 Ollama 模型目录；ComfyUI 启动时优先选择满足其依赖的现有环境。

## v3.47.15 — 启动器/更新器不再被 GBK 输出打断

实装时踩到：桌面启动（`studio.py` 读 `app.py` 输出）和更新器（`bootstrap.py` 读 `updater.py`）
都会在 `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd4` 上炸掉线程 ——
因为脚本自己设了 `PYTHONUTF8=1`，`subprocess.run(text=True)` 于是按 UTF-8 解码，
而 `nvidia-smi`／PowerShell／pip 这些原生工具输出的是 GBK。

- 34 个文件里所有读取外部进程输出的 `text=True` 都补了 `errors="replace"`：
  认不出的字节变成替换符，不再抛异常、不再打断启动/更新流程。
- 实测：`D:\ForgeForm` 从 3.25.0 升到 3.47.14 的更新全程走完（此前会在中途抛解码异常）；
  创作空间在 7860 起得来，`/healthz` 报 `version 3.47.14`、`root D:\ForgeForm-oss`。

## v3.47.14 — 模型驻留：显存够就并存，不够才按 LRU 卸

之前后端只有一个模型槽位：换模型、换阶段（出图 → 建模 → 再出图）都整体卸载再重载。
6 GB 笔记本每次切换要白等 12–15 秒（#54 实测：四档出图 22–31 s，单进程只要 8.6–16.5 s）。

- `_ModelKeeper` 改成**多条目 + 显存预算 + LRU**（`backend/backends/direct.py`）：
  同一个模型再来 → 直接复用；新模型装得下（可用显存 ≥ 需要 + 预留）→ 两个都留着；
  装不下 → 按"最久没用"逐个卸；探测不到显存则先全卸（宁慢不 OOM）。
- 策略可配：`runtime.model_residency = auto | keep | single`，`runtime.vram_reserve_gb`（默认 0.6）。
  低内存模式不再"每阶段全卸"，改为 `trim(1)` —— 只保留最近用过的那个。
- 日志会说明决定：`复用已驻留的 …` / `保留已驻留模型（可用 X ≥ 需要 Y）` / `卸载 …（腾出约 N GB）`。
- `relay.py verify --reuse-pipe`：所有档位在一个进程里跑，复用驻留模型（快，但没有进程隔离）。

## v3.47.13 — 创作空间与作品库优化

- 创作空间采用更简洁的对话布局，左侧作品库支持图片与模型预览、复制、引用和删除；可删除对话并保留作品。
- 骨骼、贴图、精修和预设动画提供对话调用与快捷处理入口；修正参考图片和骨骼模型选择。
- 支持在对话中切换已安装的图片与建模模型，手动设置随当前对话保存。
- 使用铸字状态动画与实时耗时；没有实际百分比的任务明确显示为无法量化。
- 更新下载支持镜像测速、分段下载和官方摘要校验。

## v3.47.12 — 归一化不再改坏文件；扩写上下文与 IP 提示词

笔记本 #53/#54 的 P0 全部处理：

- **`normalize_file` 幂等**（P0，#53）：原来原地覆盖，同一文件跑两次就切两刀
  （164832 → 164196 → 163370），作品被静默削掉。现在写 `<名字>.pose.json` 标记，
  再次调用直接跳过（`force=True` 才重做），第一次处理前留 `<名字>.orig.glb` 备份。
- **切底座切到位**（P1，#53）：第 3 条判据只切了 636 面（0.4%），平板还在。切完自检：
  高度没缩 4% 以上、或底面仍是大平地 → 往下多切一档（2%/4%/8%，仍受 25% 上限）。
- **`num_ctx` 提到 8192**（P0，#54）：agent 规划提示词约 3,546 token，4096 窗口只剩 12%
  给输出 → 输出 2 字符、JSON 解析失败；实测 8192 才稳定。`config_heal` 会把已有条目一起抬上来。
- **IP 角色不再"模板直出"**（P0，#54）：模板照旧保证不跑题，再**限时**（≤8 s）让对话模型
  补姿势/场景/材质/镜头细节并合并；模型超时、报错或回中文时退回模板。
- **所有图模型都吃质量档位**（P1，#54）：按插件的 guidance 缩放补档位表（快速 0.85× /
  标准 1.0× / 高 1.15× / 极致 1.25×），z_image、klein 这类固定 1.0 的不动。
- **verify 补 3D 质量指标**（P2，#54）：`_mesh` 结果带 faces / verts / watertight /
  components / bounds。

## v3.47.11 — 切底座判据换掉；内存紧张改走 offload

笔记本 #50 用真实 hy3dgen 产物验出：3.47.10 的"底部截面 > 中上部 ×1.8"对**连续收窄**的真实模型
不成立（鸭子模型底部 0.035 / 中上部 0.817，比值 0.3），而底座薄到只占 1.5% 高度，30 层采样直接跳过。

- **切底座三条判据**（`backend/mesh_pose.py`），依次尝试：
  1. 平板突宽（原判据，改 120 层采样）；
  2. **底部局部鼓包**：某层比最底层宽 3 倍、上一层骤降 —— 薄板不再被分层平均掉；
  3. **平底 + 整体扁平**（高 < 0.55×长边）且最底层水平面占比 ≥0.55 → 切最底下 2%。
     竖着的物件（杯子、支架）不适用，避免削掉真实几何。
- **日志不再空**：没切/没回正时也会写原因（`[base] 未检测到底座（比值 0.30）`、
  `[level] 底面已水平，无需回正`），`normalize_file` 保证 log 非空；新增
  `leveled_state`（rotated / already / no_base / none）区分"没检测"和"检测了但不用动"。
- **内存偏紧改走 CPU offload**（`direct._ram_decision`）：需要 6.1 GB、实际 5.5 GB 时
  不再直接失败，改用 `offload=model`（慢一点但能跑），只有差太多才报错。
- `relay.py upload`：上传任意文件（≤32 MB），调判据用的模型/产物可以直接发过来。

## v3.47.10 — 实时显卡读数 + 建模自动切底座/回正

用户反馈三件事，一起做：

- **运算时看不见显卡状态**：创作空间顶部加了一条实时读数（`ui/hardware_panel.py`）——
  GPU 利用率、显存占用/总量、温度、功率（当前/上限）、核心频率、CPU、内存。
  2 秒刷新、独立 Timer（不参与对话那 11 个输出），有负载时高亮。取不到值显示「—」而不是 0。
- **建模后自动切底座**：`backend/mesh_pose.py` 新增按「水平截面面积随高度骤降」判底座
  （平板哪怕三角形稀疏也能识别，补 `tools/trim_base.py` 只数三角形占比的漏网），
  切完保留主体连通块。
- **摆放自动回正**：先找最大的一片朝下平面转正（没有明确底面、或本来就水平时不动，
  不强扭），再居中、底面贴 Z=0。
- 两者都在 `_finalize_3d` 里跑，日志会写 `🧭 摆放归一化: …`。
- 顺带修：`trimesh.geometry.align_vectors` 在两向量接近平行时给出的旋转会掺进别的轴
  （实测 15° 倾斜被转成 12.25 的包围盒），换成显式 atan2 + 罗德里格斯。

## v3.47.9 — verify 分进程 + 连续换档不再"内存不足"

笔记本 #41 报了 verify 的另外三个坑，加上一个影响点 UI 的内存问题，一起修：

- **verify 不再默认走 flux**：`generate_images` 以前没传 `model_key`，默认值是 `flux` →
  去连 HuggingFace → 每档白等 170 s。现在模型名取
  `config.json → stages.image.default_model`（可用 `--image-model` 覆盖）。
- **每档一个子进程**：同一进程连跑四档时，上一档卸载后 RSS 不还、后几档被内存门槛挡掉。
  现在 verify 为每个档位（和 3D）各起一个子进程（`relay.py _quality` / `_mesh`），
  崩溃/超时只影响那一档。
- **上报不再丢结果**：先写 `outputs/verify/<时间>/verify.json` + 图片，再上传；
  上传失败重试 3 次，仍失败则退回非 0 并打印本地路径（笔记本实测过一次上报超时丢光数据）。
- **连续换档的内存门槛**（`backend/backends/direct.py`）：`purge()` 增加 Windows 工作集裁剪
  （`SetProcessWorkingSetSize(-1,-1)`）——以前 gc + empty_cache 之后 RSS 仍高 1.5–2 GB；
  加载前内存不够时先清理再等最多 8 秒重测，不再一句话报死。
- zip 内图片按序号命名，避免同名覆盖。

## v3.47.8 — verify 修 sys.path 与"空结果当成功"

笔记本实测（#36）：`python tools\relay.py verify` 三项全在 import 阶段崩
（`ModuleNotFoundError: No module named 'backend'`），但仍打包上传空结果、退出码 0，
附件只有 440 B —— 看起来像"验证通过"，实际一项没跑。

- **根因**：`relay.py` 算了 `ROOT` 却没放进 `sys.path`；`python tools\relay.py` 时
  `sys.path[0]` 是 `tools\`，`from backend import …` 找不到包。`report` 不 import backend，
  所以只有 verify 挂，特别隐蔽。现在模块级插入仓库根。
- **不再把失败报成成功**：对话/出图**一项都没跑成**时拒绝上传、退出码 2，并打印两边错误；
  部分成功（例如对话 OK、出图失败）仍上传证据，但 payload 带 `"ok": false` 且退出码 2。
- **异常文本不再冒充回复**：单次对话调用抛异常时记 `blank=True` + `error`，
  以前会被当成 40 字符的"答案"（正是这次空结果没被拦住的第二个原因）。

## v3.47.7 — send 支持 --text-file

- `relay.py send` 支持从文件读正文：Windows 下把含双引号的长文本传给原生 exe 会被拆成多个参数（今天实测 `unrecognized arguments`），写文件最稳。

## v3.47.6 — 验证套件变成一条命令

每轮都让对面手写探针，字段各不相同、还漏过 CFG/scheduler —— 这轮把验证固定下来：

- 新增 `python tools/relay.py verify`：对话 ×N + 出图 快速/标准（可选 `--with-3d`），
  固定采集耗时/字数/是否空/**实际** `guidance_scale`、`scheduler`、步数、图片字节数，
  打包 `verify-<版本>-<时间>.zip` 上传并在信箱留一条 `kind=verify`。
  GPU ≥ `--max-temp`（默认 85°C）直接拒绝跑，不靠对面自觉。
- `docs/RELAY-LOOP.md` 补验证套件与开机自启用例。
- `docs/CAPABILITIES.md` 记录一条实测修正：sd15 的"平行条纹+齿形崩坏"主因是
  **PNDM scheduler**，不是高 CFG（同 CFG 换 DPM-Solver++ 后消失，耗时还略降）。

## v3.47.5 — 出图档位真正作用到 CFG；噪声闸按模型族分档

笔记本（6 GB，sd15 直连）用只读钩子抓真实 kwargs，发现 `快速`/`标准` 两档的
`guidance_scale` **都是 7.5**（插件默认），档位只改了步数。三处一起修：

- **档位 → CFG 打通**：`config.json → models.image.sd15.guidance_tiers`
  （快速 6.0 / 标准 7.5 / 高质量 8.0 / 极致 8.5）存在时，`pipeline` 显式写
  `params["guidance_scale"]`，direct 后端里优先级最高。**只有声明了档位表的模型才吃档位**
  —— z_image 固定 1.0、flux2klein 1.0 这类不会被 3.0–4.0 的通用档位改糊。
  `config_heal` 会给已装 sd15 的机器补这张表。
- **噪声闸按模型族分档**：SD1.5 合法出图拉普拉斯方差 0.0161，被旧阈值 0.015 判成
  "量化坏了"。现在 `StableDiffusionPipeline` 一族用 0.08（FLUX 一族仍是 0.015），
  并支持模型配置 `noise_threshold` 覆盖；报错信息不再把"高 CFG 锐度"说成量化不兼容。
- **scheduler 可切**：sd15 默认 `DPMSolverMultistepScheduler`（12 步以下比 PNDM 稳），
  名字写错直接报错；`[direct]` 日志与 `StageResult.metadata` 记录真实
  `guidance_scale`/`scheduler`。

## v3.47.4 — 出图参数与单主体提示词

- 显式 CFG 传给直连模型，生成记录显示实际 CFG 与 scheduler，缓存按实际配置区分。
- 为单件主体加强数量约束，保留用户明确要求的多件物体；效果仍取决于模型。

## v3.47.3 — 创作空间重设计

- 重组创作空间为对话主画布与作品、项目侧栏，集中模型与质量设置，保留参考图与产物操作。

## v3.47.2 — 小模型"空回复"三连修

笔记本（RTX 3060 6 GB，只有 `qwen3.5:2b-q4_K_M`）实测：出图正常（sd15 512²，16–20 s），
但**对话 3/3 返回空**（21–25 s）。日志与证据包定位到三处配置叠加，全部收在 `config_heal` 里：

- **回退模型没装**（直接原因）：`fallback_model=gpt-oss:20b`，本机没有 → 主模型一空就 404，
  最终返回空串。现在回退模型不在 Ollama 列表里就改成 `default_model`；`_call_ollama`
  也只回退到真装了的模型，不再白等一次 404。
- **模型没有参数条目**：`models.llm.models{}` 里只有两个本机没装的模型 → 等于没配
  `num_predict/温度/num_ctx`。现在缺哪个补哪个（1200 / 0.4 / 4096）。
- **2B 级模型开着 think**：`think=low` 时先吐思考、正文为空。现在查 `/api/show` 的
  参数量与 capabilities，**小于 7B 或明确不支持 thinking 就强制 `think=false`**。
  笔记本实测：改完 3/3 非空、耗时从 21–25 s 降到 **0.5 s**。
- **`_call_ollama` 不再返回空串**：最终无正文时给一句人能看懂的说明，界面不再是空消息。
- **`relay.py loop` 不再被长轮询超时打死**：`inbox()` 把 TimeoutError/连接错误消化成
  "本轮没消息"，`loop` 另有兜底重试（现场：隧道抖动一次就 exit 1）。

## v3.47.1 — 安装收尾写对配置 + 状态不再假装"进行中"

6 GB 笔记本装完 `minimal` 后仍有三个尾巴，这版一起收掉：

- **安装收尾写对对话模型与 provider**：方案里带了 `llm` 下载，但 config_patch 不写
  `models.llm.default_model`，装完还是出厂默认 `qwen3.8:latest`（那台机器没有）——
  提示词扩写/非 Agent 路径一路 404；`agent.provider` 也会残留示例配置里的 `strata`
  （V100 的 8091，那台机器只有 Ollama）。现在装了对话模型就把 provider/默认/回退
  一起钉到这台机器上（`backend/studio.py`）。
- **`install-session.json` 不再永远停在 `running`**：装到一半关窗口/崩溃不会清文件，
  现场出现过"auto_setup 已经成功、报告里还写 running"的误报。现在按 `pid`（进程还在吗）
  与 `started_at`/mtime（超过 2–3 小时）判成 `interrupted`（`backend/studio.py`）。
- **启动自愈补两条**（`backend/config_heal.py`）：`models.llm.default_model` 不在
  Ollama 里 → 换成本机真有的（跳过 embedding 模型）；`agent.provider=strata/tuned` 但
  本机端口没监听、而 Ollama 有模型 → 换成 `ollama`。只在"有据可依"时改，读不到一律不动。
- **`auto_setup.py` 每 20 秒心跳**（"仍在进行（已 N 分）：<步骤>"）：pip 下载、SD 管线加载
  这些阶段是静默的（进度条用 `\r`，外部抓不到），之前被误判成卡死。
- **`relay.py` 报告带 profile**：`backend.mode / image / 3d / agent.provider /
  llm.default_model / 已装 Ollama 模型 / runtime.low_memory`，服务端不用再问一轮。

## v3.47.0 — 按能力矩阵补正版本

本版**不改功能**，只把版本号补正到与能力集合一致，并把"版本号 ≠ 能力全开"写清楚。

- 新增 `docs/CAPABILITIES.md`：能力矩阵（能力 / 产品入口 / 硬依赖 / 本机实测 / 判定）+ 版本号规则。
  规则：能力被移除或破坏性变化 → 主版本；新增或恢复一项用户可见能力 → 次版本；只修缺陷 → 修订。
- 依据：自 3.43.0 起新增/恢复了四项用户可见能力 —— 一键装齐（`auto_setup.py`）、
  双端循环（`relay.py` + 站点 `/api/relay`）、诊断摘要上传（`/v1/diagnostics`）、
  PyTorch 国内镜像安装；3.43.1–3.46.2 当时按"修缺陷"发，这一版按能力集合补成次版本。
- 矩阵如实标注：本机（V100）骨骼/STL/装齐/循环/诊断/PyTorch 就绪；出图、贴图、多视图、精修
  缺的是 ComfyUI 服务或权重，不是代码；笔记本（6 GB）卡在"装到一半"，按 6 GB 文档重装即可。

## v3.46.2 — 信箱令牌可放本地文件

`tools/relay.py` 现在优先读 `runtime/relay.json`（`{url, room, token}`，`runtime/` 不入库），
环境变量仍然可用。笔记本上的 agent 不用每次调用都设一遍 `RELAY_TOKEN`，
命令简化成 `python tools/relay.py report` / `loop`。

## v3.46.1 — 双端循环：笔记本采集 ↔ 服务端修铸想

给「笔记本上跑铸想的 DeepSeek Harness」和「改代码这一侧」之间接上回路，靠 zykt.space 中转：

- 新增 `tools/relay.py`：`report`（采集版本/健康检查/日志包并上传）、`inbox`（读消息）、
  `release`（通知笔记本有新版本）、`fetch`（取附件）、`loop`（上报 → 等发版 →
  `bootstrap.py --auto-update` + `auto_setup.py` → 再上报，一直往复）。
- 站点新增 `/api/relay`（消息 ≤64KB）与 `/api/relay/blob`（附件 ≤32MB），仅凭
  `RELAY_TOKEN` 认证，不碰站点登录态；文件存储在 `data/relay/`。
- 铸想自带的诊断摘要通道（Studio「上传诊断」）可直接指向 `https://zykt.space`，
  由站点转发到本机 18761 接收器，落盘在 `%LOCALAPPDATA%\ForgeFormDiagnostics`。
- 文档 `docs/RELAY-LOOP.md`：两条通道的分工、两把令牌在哪、一轮完整时序，
  以及给笔记本 DSH 的提示词。

## v3.46.0 — PyTorch 安装恢复

- PyTorch 镜像请求更快超时重试，连续无可观察活动时切换来源；取消时停止回退。
- 安装进度和手动诊断摘要显示 PyTorch 来源，摘要接收端继续兼容旧版。

## v3.45.0 — 安装诊断增强

- 手动诊断摘要增加白名单安装阶段、状态、依赖名和最近错误类型；接收端兼容旧版摘要。
- 原始日志、对话、路径和令牌不会进入摘要；未识别的字段显示未知。

## v3.44.0 — 手动诊断摘要分享

- 版本页面支持预览、开启和手动上传白名单诊断摘要；默认接收地址为 zykt.space，令牌仅在本次运行保存。
- 摘要仅包含版本、日志类别与已知故障次数，不发送原始日志或对话内容。
- 依赖安装持续有读写但无输出时，周期性显示运行时间。

## v3.43.1 — PyTorch 改走国内镜像（安装不再卡 10 分钟）

6 GB 笔记本装到第 1/3 步（基础环境与推理组件）反复失败，日志是
「依赖安装连续 10 分钟无输出，已停止」——每次都卡在
`pip install torch --index-url download.pytorch.org/whl/cu126`。

- **根因**：国内访问 pytorch 官方源常常"能握手、然后 0 字节"，pip 既不输出也不写盘，安装器的空闲看门狗只能判死。之前的注释还写着"阿里云没有 cu126 轮子"，实际有：torch 2.6–2.14.1、torchvision 0.21–0.29.1 的 `win_amd64` 轮子都在（`torch-2.14.1+cu126` 实测 2.48 GB，`torchvision-0.29.1+cu126` 5.8 MB 已实下验证）。
- **改法**：新增 `backend/torch_install.py`。先读阿里云 `pytorch-wheels/cu126` 目录清单，按目标解释器的 cp 标签挑**成对**版本（torch 2.N ↔ torchvision 0.(N+15)），用 `--find-links` 钉死 `torch==2.14.1+cu126` / `torchvision==0.29.1+cu126` 安装；镜像不可用或装失败再回落官方源。钉死版本是必须的：只给 `--index-url` 时 pip 会选 PyPI 上版本号更高但**CPU 版**的 torch，装完 `torch.cuda` 不可用。
- `FORGEFORM_TORCH_TAG=cu128` 可换 CUDA 轮子标签；安装日志会打印实际来源（`aliyun-pytorch-wheels` / `pytorch-official`）。
- 测试：`tests/test_torch_install.py` 8 项（清单解析、版本配对、镜像优先、失败回落、补丁参数透传、双源都失败报错）。

## v3.43.0 — 一条命令装齐（自动选方案）

- 新增 `python tools/auto_setup.py` / 双击 `装齐.bat`：自动探测显卡与内存 → 自动选适配方案 → 装 CUDA 版 PyTorch、diffusers、Hunyuan3D、Ollama 后台运行时、按显存自动选的对话模型、出图与建模权重 → 全部成功才写 `config.json` → 跑一次部署体检。
- 6 GB 笔记本（RTX 3060 Laptop 一类）会自动选 `starter`：**直连 SD1.5 + Hunyuan3D-2mini，不装 ComfyUI**，约 17 GB。以前文档让人分别跑 `bootstrap_models --only direct` 和 `--only image`，前者不含出图、后者下的是 6 GB 卡跑不动的 Z-Image —— 做完依然没有能用的出图路径。
- 断点续装：上次停在半路（`runtime/install-session.json`）时自动续，不从头下几十 GB；`Ctrl+C` 安全暂停；`--restart` 才重来。`--dry-run` 先看清单，`--verify` 装完真出一张图。
- 不覆盖方案自带的对话模型：按整机显存"挑最大的"会在 32 GB 卡上选 27B（16 GB），装完和 ComfyUI/建模抢显存；`--llm` 显式指定时才覆盖，且仍检查放不放得下。
- 已经能出图/建模的机器直接跳过（`--force` 才重装）：避免"自动装齐"在 ComfyUI 只是没启动的机器上重下 27 GB 并改掉现有配置。
- `一键开始.ps1`：体检不通过时不再只让人手动修，直接调用自动装齐，装完继续启动。
- 修版本/更新提示不刷新的问题：`start.ps1` 的自检原来要求 `python` 在 PATH 上，而安装器自带 `.venv` 且不改 PATH，于是自检被**静默跳过** —— `logs/bootstrap.json` 一直停在上次运行的旧版本，界面看起来"更新了还是老版本"。现在优先用 `.venv\Scripts\python.exe`，都不存在时明确打印跳过原因。

## v3.42.1 — 对话模型 404 与笔记本自检修复

按 2026-12-03 的笔记本（RTX 3060 Laptop 6 GB / 16 GB 内存）运行日志逐条修：

- **对话"变呆"的真因**：config 里的对话模型那台机器没装，Ollama 对 `/api/generate` 一律回 404，每句话都白发两次请求再回退关键词模板。现在发请求前按 `/api/tags` 校正模型名，缺了就换成本机已装的（同族优先、其次 qwen），只提示一次；一个模型都没装时立刻给结论，不再重复 404。冷启动也不再每句话刷一遍"先热身"。
- **聊天流式漏了远程通道**：`provider=remote` 时只有非流式（提示词扩写等）走远程，聊天走的还是 Ollama 原生接口，于是同一份配置下"只有聊天变呆"。流式现在也走 OpenAI 兼容通道，远程没有产出再回退本地。
- **没装 ComfyUI 不再瞎启动**：`COMFYUI_DIR` 指向不存在的目录时，旧代码照样 `Popen(cwd=...)`，Windows 抛 `[WinError 267] 目录名称无效`，用户只看到一行天书，随后出图报 connection refused。现在先解析真实安装位置（环境变量 → config → 常见位置），找不到就明确说"未安装 + 怎么装"，并跳过那项模型权重检查（原来是 `0/8 缺少 FLUX…` 的噪音）。
- **GPU 自检不再崩**：那台机器的 `nvidia-smi` 温度字段是 `74.16`、功耗墙是 `[N/A]`，`int()` 直接抛 `invalid literal for int()`，导致温度/功率墙检查整项消失。改为容错解析（`backend/nvparse.py`），温度看门狗、直连后端、绑定模块共用同一份。
- **不再白等 60 秒**：同一处解析问题让温度看门狗把"读不出来"当成"很热"，每次生成先空转 60 s，最后还打一行"GPU 超过 90°C 且等待降温超时"（实际只有 63°C）。现在读不出温度就放行，真过热才等。
- **生图失败给可执行原因**：失败时不再只说"请重试"，而是带出真实原因（如 ComfyUI 没在运行 + 该跑什么）。
- 顺手消掉 Gradio 启动时的 `Chatbot type` / `allow_tags` 弃用警告。

## v3.42.0 — 创作空间与依赖安装反馈

- 重整创作空间布局，突出对话、生成流程与产物操作，适配笔记本屏幕。
- 固定已验证的背景移除依赖版本，减少首次安装时的依赖回溯；支持 pip 时显示下载字节进度，兼容旧版 pip。
- 修复依赖安装再次进入静默时提示可能不再出现的问题，区分模型文件下载和环境安装进度。

## v3.41.0 — 环境修复与创作体验

- 修复已有 CPU 版 PyTorch 导致 CUDA 依赖安装后仍不可用的问题；增强依赖源回退及安装阶段的实际 GPU 检查。
- 改善创作区域和模型名称展示，支持选中产物后使用 Ctrl+Shift+C 复制文件，另可复制路径。
- 修复对话回复持久化、上下文读取、项目切换与生成结果预览的衔接。
- 后台检查新版本，在侧边栏提示，不阻塞离线启动；更新仍由用户主动操作。

## v3.40.0 — 对话模型并行下载与安装进度

- 安装 Ollama 运行时的同时，预下载所选官方对话模型的文件；按模型 SHA-256 校验，服务就绪后通过 Ollama 本机 API 登记，再完成模型拉取和验证。预下载不可用时回退到 Ollama 自身下载。
- 官方模型文件按哈希保存断点，即使下载源未提供强 ETag，也能继续已完成的分片；恢复后整文件校验。中断后运行时已安装的情况也会继续已有预下载任务。
- 安装界面的基础环境任务显示具体阶段；pip 长时间无输出时会记录提示，连续 10 分钟无输出后停止并给出重试信息。网络请求超时与重试次数有所收敛。

## v3.39.2 — Ollama 模型目录回退

- 启动 Ollama 前检查用户设置的模型目录；无效或不可写时，仅为铸想启动的服务使用可写的铸想模型目录，并记录原因。
- 保持用户系统环境变量和原有模型文件不变；记录回退目录，以便安装续传和重启后继续使用。

## v3.39.1 — 本机服务兼容与端口冲突

- 创作空间启动时查找铸想自带的 Ollama 运行时，不依赖安装设备的系统 PATH。
- 工作台核验创作服务的本机安装身份；端口被其他程序占用或启动时被抢占时自动选择可用端口，避免连接到错误服务。
- 说明本机回环地址在每台设备各自生效，不依赖开发设备的局域网 IP。

## v3.39.0 — 后台对话运行时与离线启动

- 新安装使用 Ollama 官方 Windows 独立运行时，通过后台服务运行本地模型，无需打开 Ollama 桌面程序或登录；保留已有 Ollama 安装。
- 运行时压缩包使用固定缓存和支持文件标识的分片续传，下载完成后校验官方 SHA-256，再安全解压。自行启动的 Ollama 服务保留原生模型分片，恢复时固定原选模型。
- 后台服务延长启动等待并验证本机 API；失败时记录服务日志，协助判断端口占用、驱动或运行时问题。
- 已准备好的桌面环境直接启动，不等待网络或可选组件安装；首次安装缺少必要运行时仍需联网。

## v3.38.2 — 贴图和绑骨失败提示

- 模板绑骨失败时保留真实错误，修复异常分支引用未定义变量的问题。
- RigAnything 启动前检查源码、配置和权重；缺失时列明具体文件。
- 贴图环境不完整时在能力工作台显示缺少的节点和权重，不只显示“自检未通过”。

## v3.38.1 — Ollama 自动安装与验证

- 系统安装源报告成功后确认可执行程序存在，否则切换到经过哈希和签名校验的安装包。
- 安装器只等待安装进程，不捕获可能被后台程序继承的日志管道；支持查找 Windows 自定义安装位置。
- 模型拉取指向铸想实际使用的本机服务，并在提交配置前验证所选模型已在 Ollama 中出现。

## v3.38.0 — 安装续传与环境检测

- 安装任务支持暂停和继续；退出后保留所选方案和下载断点，可在下次启动时继续。没有强文件标识的来源会安全地重新下载该文件。
- 恢复下载时优先尝试与已有分片匹配的来源，减少因切换镜像造成的重复下载；保留并行下载和来源故障回退。
- 启动时复用上次完整检测结果并刷新易变资源和服务状态，仍可手动重新完整检测；版本更新后重新检测。
- 分别显示 NVIDIA 驱动支持的 CUDA 版本和检测到的本机 CUDA 工具包版本；不适合当前配置的方案仍显示但不可安装。

## v3.8.0 — 多视图重建 / 小壳过滤 / 精修与绑定（2026-11-26）

这一版把两条并行研究线合并进来：Codex 那边做的**四视图编排与参考图编辑**，
和本仓库做的**六方向实测**（贴图 / 骨骼 / 运动 / 精度 / 多视图 / 低显存）。
所有数字都来自本机 V100 32G 实测，不是估算。

**新增：多视图重建（真实照片）**

- `Pipeline.generate_3d_multiview(views)`：四张真实照片直传 2mv
  - 实测 **84 s / 490,754 面 / 水密**，优于单图路径（同一架飞机：多视图 0.4872 vs 单图 0.4709）
  - **不做任何预处理**（不抠图、不正交化、不做尺度归一）——实测预遮罩会把 0.4872 打到 0.3112
  - 强制 `Hunyuan3D-2mv-*` 模式；不调用 `/free`（会卸载抠图模型导致必崩）
- `backend/multiview_prompt.py`：文字引导的前视图编辑 + 透明通道重接 + 视图顺序校验
- `backend/view_classifier.py`：本地 VLM 给出 front/back/left/right 建议，**判不准的一律不猜**
  - 修了一处「视图有空洞却返回空且无原因」的静默失败

**新增：小壳过滤**

- `mesh_optimizer.OptConfig.debris_min_faces` / `debris_min_ratio` + `_remove_debris()`
  - 只删「面数低于绝对下限且占比低于阈值」的碎块，保留浮筒/眼镜腿这类有意义的分离件
  - 实测依据：Direct3D-V3 输出 1,290 个连通块，其中 1,275 个是 <100 面碎壳（合计 0.86% 面）
- `Pipeline._drop_debris()` 接在 3D 质量闸前，碎壳云不再被一刀判死

**新增：精修与自动绑定（可选增强档）**

- `tools/asset_refine_rig.py`
  - `refine`：Direct3D-V3 512 档精修（32.5 s / 5.8 GiB / 输出水密）
  - `rig`：自动绑定（模板骨架 8–68 s，零显存；RigAnything 52 s / 4.7 GB / 52 根语义骨）
- `backend/rigging.py`：绑定调度与守门（占位锁、GPU 争用检查、**用二进制校验 GLB 里真有 skin**）
  - 换掉了原实现的 UniRig 后端：实测 UniRig 硬依赖 flash_attn，FA2 无 sm70 内核，V100 上跑不起来

**修复**

- 直连后端忽略 `max_facenum`：2mini@512 一度吐出 327 万面（应为 20 万）
- `generate_3d()` 支持 `seed` 参数（原来写死 `-1`，不可复现）
- `hunyuan21` 插件缺 `path` 导致一直「未就绪」——高质量模型其实从未真正可用
- 3D-Pack Paint PBR 硬编码 `snapshot_download`，本地已有 6.41 GB 权重仍会联网拉 11 GB
  → 补丁优先本地目录（`FORGEFORM_PAINT_PBR_DIR`），重启 ComfyUI 生效

**测试**

- 新增 20 个回归测试：`tests/test_multiview_and_debris.py`、`tests/test_codex_merge.py`
- 全量测试通过（含 172 个流程契约测试）

**文档**

- `docs/RESEARCH-MASTER-2026-11-26.md`：六方向总表（贴图 / 骨骼 / 运动 / 精度 / 多视图 / 低显存）
- `docs/RESEARCH-BRIEF-6DIRECTIONS-2026-11-26.md`：本机环境事实与踩坑清单
- `docs/MERGE-CODEX-2026-11-26.md`：这次合并做了什么、拒了什么、为什么

## v3.14.0 — 新增 SDXL / FLUX-schnell / Hunyuan3D-2.0 / Qwen2.5（2026-11-28）

按"试试别的生图建模和语言模型"实测，跑了四个新模型：

**生图**
- **SDXL Base 1.0**：10 s / 1024²（新增 checkpoint 工作流分支，
  原来只能跑 UNETLoader 型模型，SDXL 这类打包 checkpoint 跑不了）
- **FLUX.1-schnell FP8**：25 s / 4 步（复用现有 flux 工作流）

**建模**
- **Hunyuan3D-2.0**：加载 47 s + 推理 34 s / 32 万面 / 5.6 MB

**语言**
- Qwen2.5-1.5B：1.4–2.1 s，但输出质量不稳（中文、自相矛盾）
- **Qwen2.5-7B：2.1–2.7 s，英文 IMAGE + 中文 3D 两段格式稳定** ← 推荐

顺手修：`friendly_errors` 把 `400 Bad Request ...:8188/prompt` 误判成"ComfyUI 没在运行"。

详见 `docs/NEW-MODELS-2026-11-28.md`。

## v3.13.3 — 生成的模型自动进产物库 + 改一版真的会改（2026-11-28）

真机测出来两个问题：

1. **生成的 3D 模型不进产物库**——只有后处理（贴图/骨骼/精修）会登记，
   左列看不到刚建的模型，也就没法"引用/改一版"
   → 在 `generate_3d` 成功返回处自动登记（带 `source_image`、面数、水密、连通块）

2. **"改一版"原来等于没改**——只拿旧图重跑一遍 3D，结构完全不变
   → 改成：先按新要求重新出图，再拿新图建模

实测（马克杯，要求"把手改粗、杯身加高"）：

```
原版：100,000 面 / 尺寸 2.0×1.7×1.4
改一版：100,000 面 / 尺寸 2.0×1.5×1.4   （89–121 s）
```

另外把 `revise` 里的 Pipeline 改成懒创建：没有来源图时直接给提示，
不会先去读 config 然后抛 `FileNotFoundError`。

## v3.13.2 — README 补管理能力（2026-11-28）

新增这一轮做的东西在界面上到底在哪、怎么用：

- 右列「模型管理」：下拉 / 设为默认 / 下载 / 删除 + 已装数与磁盘占用
- 左列产物库：可读描述 / 删除（只删库副本）/ 引用 / 改一版
- 首屏提示条：缺什么 + 跑哪条命令，装好自动消失
- 防护三条：显存互斥、掉线 90 秒给结论、无 LLM 时扩写走规则
- 网络：GitHub 与 pip 镜像内置，不需要 Steam++

## v3.13.1 — 模型接口实测（2026-11-28）

把新增的 HTTP 接口真跑了一遍（带/不带 token）：

| 接口 | 结果 |
|---|---|
| `GET /models` | 200，返回 10 个模型 + 用量（已装 0/10、剩 473.9 GB） |
| `POST /models/switch` 无 token | **403**（需要 X-Ops-Token） |
| `POST /models/switch` 带 token | 200，active 写入 |
| `DELETE /models/{kind}/{key}` 无 token | **403** |
| `DELETE /models/{kind}/{key}` 带 token | 200，文件被删 |

过程中发现一个真问题：**配置里自带 `checkpoint` 的模型（用户自己加的、或改过文件名）
列表显示"已装"、删除却说"找不到权重文件"**。

修法：`_weight_files()` 除了内置路径表，再按 `checkpoint` 字段在
`models/{diffusion_models,unet,checkpoints}/<name>` 里找。补了对应测试。

## v3.13.0 — 七项能力全面核查完成（2026-11-28）

用户点名的七项，逐项实测并修完：

1. **资源防护**：`gpu_guard` 互斥 + 让出显存（3D 前 12,730 → 498 MiB）
2. **GitHub 加速内置**：`backend/mirrors.py`，不再需要 Steam++
3. **模型管理**：列表/切换/下载/删除 + 右列面板 + HTTP 接口 + `models.active` 生效
4. **LLM 扩写**：无对话模型时规则兜底（原来静默不生效）
5. **产物操作**：删除/引用/改一版 + 可读描述 + 左列按钮
6. **对话侧**：意图命中修 2 处（idle/editing 未归一、3d 阶段一律导出）、
   同组记忆/换组/切回全部回归
7. **稳定性**：掉线 90 s 放弃 + 人话提示、连续生成无漂移、显存被占仍可用、无 LLM 可手动

测试从 152 → 190+ 条；新增 `docs/STABILITY-2026-11-28.md` 与验证汇总第九章。

## v3.12.4 — 稳定性：掉线不再无限轮询（2026-11-28）

故障演练跑出来的最严重一条：**ComfyUI 在生成中被关掉/崩溃时，客户端会无限轮询**。
实测跑到 `Polling error (x36)`，10 分钟以上不给结论，用户只看到"卡住"。

修：
- 连续掉线 18 次（约 90 秒）放弃，返回
  `ComfyUI 断开了（生成中被关闭或崩溃）。重新打开 ComfyUI 后再点一次生成。`
- 实测总耗时 **163 秒** 给出结论（修复前是无限等）
- pipeline 不再把底层原因吞成"ComfyUI 未返回图片"，而是透传具体原因
- 重启 ComfyUI 后立即再生成 → **18 秒成功**，不用重启铸想

其余稳定性实测（详见 `docs/STABILITY-2026-11-28.md`）：
- 连续出图 18 → 9 → 9 秒，连续建模 73 → 55 秒，无漂移、无泄漏
- 显存被占 26 GB 时，2mini 建模仍成功（63 秒，需约 5 GB）
- 对话模型不可用时，手动路径照常回复并写入需求（回退关键词路径）

## v3.12.3 — 意图命中修两个真 bug（2026-11-28）

真机跑 10 句典型输入，命中率原来是**灾难级**：

| 输入 | 阶段 | 修复前 | 修复后 |
|---|---|---|---|
| 做个手机支架 | idle | UNKNOWN | DESCRIBE_OBJECT |
| 把把手加粗一点 | 3d | **EXPORT_STL** | REFINE |
| 换个颜色，蓝色 | 3d | **EXPORT_STL** | REFINE |
| 加个圆柱底座 | 3d | **EXPORT_STL** | REFINE |
| 再做一个笔筒 | 3d | UNKNOWN | DESCRIBE_OBJECT |
| 重来 | 3d | UNKNOWN | REGENERATE |
| 这个打印要多久 | 3d | **OPEN_BAMBU** | UNKNOWN（当提问） |
| 多少钱 | idle | DESCRIBE_OBJECT | UNKNOWN（当提问） |

两个根因：
1. 阶段名 `idle` / `editing` 没被识别（代码里真实存在），所有输入落 UNKNOWN
2. `3d` 阶段对任何不认识的话都 `return EXPORT_STL` —— 用户想改模型，系统却在导出

修法：阶段名归一（idle→empty、editing→selecting）；3d 阶段按
「提问 → 换新东西 → 重来 → 确认 → 修改 → 重建 → 导出 → 打印」排序，
兜底改成 UNKNOWN 交给上层，不再默认导出。

对话侧同时补了回归：同组记忆、换东西自动开新组、切回续聊（`tests/test_conversation_memory.py`）。

## v3.12.2 — 产物操作：删除 / 引用 / 改一版（2026-11-28）

之前产物库只有"刷新 + 打开"。现在左列加了三个按钮（`backend/asset_ops.py`）：

- **删除**：删库里那份副本 + 索引；用户原始文件不动（实测：副本没了、原始文件还在）
- **引用**：把产物路径交给上层当输入（图/模型都能引）
- **改一版**：选中产物后在对话里说怎么改，按新要求重出
- 每条产物给可读描述：`mesh · 1.2 MB · 69,452 面 · 不水密 · 2026-11-28 13:44`

实测：登记真模型 → 下拉能选到（值是路径）→ 反查 id → 引用 / 删除都通。
顺手修了下拉值兼容：`asset_ui.choices()` 给的是**路径**，不是 `标题 (id)`，
按钮原来会误报"先选一个产物"。

## v3.12.1 — 模型管理 + 扩写兜底（2026-11-28）

### 1. 模型管理（单独下载 / 切换 / 删除）

新增 `backend/model_manager.py` + `backend/model_ui.py` + 右列面板：

- `list_models()`：每个模型的名字、类型、体积、是否就位、权重路径
- `switch(kind, key)`：设默认（写 `models.active`，启动时优先用它）
- `delete(kind, key)`：只删这个模型自己的权重（共享 VAE/编码器不动），
  删完自动把 active 切到其它可用模型
- 面板三个按钮：设为默认 / 下载 / 删除；下方显示"已装 x/y · 占 x GB · 剩 x GB"
- HTTP：`GET /models`、`POST /models/switch`、`DELETE /models/{kind}/{key}`、
  `POST /models/download`（写操作要 X-Ops-Token）

真机实测：切换 z_image/hunyuan_mini → 出图 25 s → 建模 71 s 全通；
删除能力用临时条目验证（文件被删、配置自动切换）。

### 2. 扩写不再"静默不生效"

实测：llama-server / Ollama / Strata 都没起时，`enhance_prompt` 直接返回原文，
日志只有一行 warning，用户以为扩写生效了。

现在没有 LLM 时走 `backend/prompt_enhance.py` 的规则兜底：
抽尺寸（90mm / 9 厘米 → mm）、补 `single object / 纯白背景`、拆 IMAGE/3D 两段
（3D 段强调水密、壁厚、底面平整），并在日志里明说"规则兜底，无可用对话模型"。

## v3.12.0 — 并发防护 + 内置 GitHub 加速（2026-11-28）

### 1. 出图/建模/能力台互斥，避免"两个模型同时占显存"

新增 `backend/gpu_guard.py`：全局"重活槽位"。
- `generate_images` / `generate_3d` / `generate_3d_multiview` / 五个能力函数全部包上
- 新任务进来时先调用注册的 releaser（`pipeline._free_vram`）把上一个模型的显存让出来
- `gpu_guard.status()` 能看到当前占用者与已占时长；`busy_message()` 给一句人话提示

实测单元覆盖：串行化、让出回调、状态与提示、两类入口都被包上（`tests/test_guard_and_mirrors.py`）。

### 2. GitHub 加速内置，不再需要 Steam++

新增 `backend/mirrors.py`：
- `gh_url()` / `gh_urls()`：任何 github.com / raw.githubusercontent.com 链接自动加镜像前缀
- 顺序：`gh-proxy.com → ghfast.top → 直连`，可在 `config.json → network.github_mirrors` 覆盖，
  或环境变量 `FORGEFORM_GH_MIRROR` 单独指定
- `clone()`：git clone 也走镜像（实测直连会 0 字节卡死）
- `pip_args()`：与 `tools/pip_mirror.py` 同一套国内源

已接入 `tools/bootstrap.py`（原来的下载脚本直接用 github API/直链）。

## v3.11.2 — 显存实测（2026-11-28）

新增 `tools/measure_vram.py`：跑单个任务时每 1.5 s 采一次 `nvidia-smi`，报峰值/基线/增量。
本轮实测（V100 32G）：

| 任务 | 耗时 | 峰值 | 实际占用 |
|---|---|---|---|
| z_image 出图 1024²/4 步 | 28 s | 17,670 MiB | ≈16.5 GB |
| 2mini 图→3D（12 万面） | 71 s | 5,247 MiB | ≈4.6 GB |

另外确认：3D 之前铸想会释放 ComfyUI 模型，显存从 12,730 MiB 回落到 498 MiB，
"出图和建模不能同时占着"这条机制是有效的。

## v3.11.1 — pip 静默挂死修复（2026-11-28）

真跑 `first_run.py --yes --with-image` 时卡了 17 分钟：日志停在"hy3dgen 权重完成"，
进程还在、CPU 不动。根因是 `bootstrap_models.py` 内部 pip 用**默认源 pypi.org**，
在国内会静默挂住。

修法：新增 `tools/pip_mirror.py` 统一入口——先看用户配的 `PIP_INDEX_URL`，
再依次试清华 → 阿里云 → 官方源，每个源带超时，全失败才报错并列出试过的源。
`bootstrap_models.py` 与 `install_comfy.py` 的所有 pip 调用都改走它。

修完实测（干净解压 v3.11.0 + 这两个补丁）：

```
first_run.py --yes --with-image   → 装完输出"装好了。启动：python app.py"
文→图 19 s · 图→3D 71 s · STL 90 mm 水密 3.8 MB（实测 90.0×90.0×62.9 mm）
```

## v3.11.0 — 一条命令装完（2026-11-28）

用户最常问的是「我该跑哪条命令」。之前要跑三条，还得知道顺序。现在：

```powershell
python tools/first_run.py                 # 体检 → 装最小集（12 GB）→ 复检 → 告诉你启动命令
python tools/first_run.py --with-image    # 连出图栈一起装（+11 GB）
python tools/first_run.py --dry-run       # 只看会做什么
```

- 幂等：已经装了就跳过，直接告诉你怎么启动
- `--yes` 免交互（CI / 脚本用）
- 装完自动跑 `capability_doctor`，哪几项能用一眼看到
- 首屏提示条与 README 都改成推荐这一条命令

## v3.10.1 — 首次用户验收记录（2026-11-28）

按"用户第一次打开"的顺序把 v3.10.0 完整走了一遍，全部真数字（写进
`docs/INSTALL-FROM-SCRATCH.md` 第 11 节）：

- 解压 → 起界面（零模型）→ **提示条出现**「还差：建模权重、出图模型」
- `doctor --fix` 9/10 · `--only direct` 174 s · `--only image` 564 s
- 重启界面 → **提示条自动消失**
- 文→图 25 s → 图→3D 72 s → 2.6 MB GLB（质量闸通过）
- 产品自带 `export_stl(90 mm)` 12.1 s → 3.8 MB / 8 万面 / 水密 / **实测 90.0×90.0×69.5 mm**

从解压到拿到可打印 STL：安装 13 分钟 + 生成 97 秒。

## v3.10.0 — 首屏环境提示（2026-11-28）

用户装完解压直接 `python app.py` 时，往往一个模型都没有，界面上却看不出"少了什么"。

现在聊天区顶部会出现一条提示（纯本地文件检查，不连任何服务）：

```
还差：建模权重、出图模型
在项目目录执行：python tools/bootstrap_models.py --only direct ｜ --only image
（第一次约 2–8 分钟，之后就一直可用）
已经装了却没识别到？跑 python tools/doctor.py --fix 再刷新本页。
```

模型齐了整条自动消失，不打扰。

## v3.9.9 — 错误提示翻译成人话（2026-11-28）

零模型 / 没起 ComfyUI 时，用户原来看到的是：

```
HTTPConnectionPool(host='127.0.0.1', port=8188): Max retries exceeded ...
Repo id must use alphanumeric chars, '-' or '.': 'D:\models\hy3dgen\hunyuan3d-2mini'
```

现在统一翻译成「一句结论 + 一条命令 + 原始信息」：

```
ComfyUI 没在运行（出图/贴图/多视图都要它）。
→ python tools/install_comfy.py   然后重开一次铸想
（原始信息：HTTPConnectionPool(...)）
```

覆盖 7 类高频失败：ComfyUI 未运行、权重缺失、缺依赖、编译型 CUDA 扩展、
显存不足、API key、超时。未知错误原样透传，不吞信息。

## v3.9.8 — README 换成实测过的路径（2026-11-28）

README 之前还写着 v3.8.0 的旧流程（setup 向导、8.2 GB 方案表），和现在的实测路径对不上。

- 「实测」表全部换成 2026-11-28 的真数字：5 个图像模型、3 档建模、全链路 90 s
- 「快速开始」改成三条命令（doctor --fix / bootstrap --only direct / --only image）
- 新增套件一览表（体积 + 实测耗时）
- 新增「能力就绪状态」表：3 项 ✅、3 项 ⛔ 并写明根因
- 更新到 v3.9.7 发布包

## v3.9.7 — 出图最小集 + 文→图→3D 78 秒（2026-11-28）

新增 `--only image` 套件：Z-Image Turbo int8（5.8 GB）+ Qwen3-4B fp8（5.2 GB）+ VAE（0.3 GB），
外加自动装 ComfyUI 运行环境（venv + torch 2.7 + 依赖）。

干净安装实测：

| 环节 | 耗时 |
|---|---|
| `--only direct`（hy3dgen 12 GB） | 147 s |
| `--only image`（11 GB + ComfyUI 环境） | 472 s |
| z_image 出图 1024²/4 步 | 18 s |
| 2mini 图→3D（10 万面） | 68 s |
| **文→图→3D 一次跑完** | **78 s** |

同时修：`_ensure_comfy_env` 未定义（image 套件必崩）、权重已下完时空下载 job 导致假失败。

## v3.9.6 — 干净安装实测修掉 bootstrap 四个问题（2026-11-28）

在**全新解压的发布包**上真跑 `bootstrap_models.py --only core`，暴露出四个问题：

1. **`PACK_PIP` 未定义** → `NameError`，3D-Pack 依赖整段失败（发布包里真实存在）
2. **干净安装没有 config.json**（只有 config.example.json）→ 写配置必失败
3. **体检用 `doctor.py` 而不是 `--fix`** → 缺 outputs/logs/projects/temp 报错
4. **依赖装错解释器**：bootstrap 用 `sys.executable` 装 3D-Pack 依赖，
   而 ComfyUI 实际跑在 `install_comfy.py` 建的 venv 里 → "依赖装好了 ComfyUI 还是 import 失败"

修完实测（干净解压包）：

```
bootstrap --only core     86s  → ComfyUI 源码 + 3D-Pack + 4.6GB 权重 + 依赖 + 配置 + doctor 通过
bootstrap --only core     13s  （幂等复跑）
bootstrap --only direct  147s  → hy3dgen 2mini 12GB 权重
图→3D（direct 2mini）      75s  → 100,000 面 / 1 连通块 / 质量闸通过 / 1.7MB GLB
骨骼（模板）               28s  → 14 关节
UI（7868）                 起得来，首页 374 KB
```

新增 `--only direct` 套件：只下 hy3dgen 直连权重（不依赖 ComfyUI 节点），
这是本机实测最稳的图生 3D 路径。

## v3.9.5 — install_comfy 收尾与自检（2026-11-28）

- `--verify-only`：不重装，只验证现有 ComfyUI 的节点与能力状态（13 秒出结果）
- `--stubs`：可选装 pytorch3d/nvdiffrast 占位包（排查 import 失败用）
- 收尾打印能力就绪情况（之前被吞掉），并给出下一步命令
- 在**全新解压的发布包**上实测：479 秒装完、ComfyUI 1097 节点、GGUF 可用

## v3.9.4 — ComfyUI 一键安装脚本（2026-11-28）

新增 `tools/install_comfy.py`：把端到端实测里踩过的 ComfyUI 安装步骤固化成一条命令。

```
python tools/install_comfy.py
# venv(D盘) → torch 2.7.1+cu126 → ComfyUI 源码(zip) → requirements(过滤模板包)
# → 3D-Pack/GGUF 节点包 → 39 个实测缺失依赖 → kiui/utils3d → 启动并验证节点
# → 输出五项能力就绪情况
```

实测：479 秒装完，ComfyUI 起在 8188，1097 个节点，GGUF 加载器可用。
关键保护：**覆盖源码时绝不删 `models/`**（之前因此白下 11 GB 权重）。

新增 `tools/make_cuda_stubs.py`：给 `pytorch3d` / `nvdiffrast` 生成占位包，
用于排查"缺编译扩展导致整个节点包 import 失败"的问题。
实测结论：占位包能让部分包 import 通过，但 3D-Pack 在 import 阶段真实调用 pytorch3d，
绕不过去 —— 多视图仍需真正编译 pytorch3d。

## v3.9.3 — 能力就绪检查（2026-11-28）

新增 `tools/capability_doctor.py`：一条命令列出五项能力的状态与补法，
并接进 `tools/doctor.py` 的输出。

端到端实测发现，五项能力失败时的报错各不相同（缺脚本/缺权重/缺 CUDA 扩展/缺基础工程），
日志散落在不同位置，用户根本不知道该补什么。现在：

```
能力就绪：
 ✓ 骨骼绑定   模板骨架（纯 CPU，实测 53 s / 14 关节）
 ✓ 动画      5 个预烘焙动作（52 骨）
 ✗ 贴图 PBR  缺节点：…；缺权重：models/diffusers/hunyuan3d-paintpbr（约 6.4 GB）
     → 装 ComfyUI-Hunyuan3D-Paint 节点包 + 权重
 ✗ 精修      缺权重 shape_transformers_512（4.6 GB）
 ✗ 多视图     缺 2mv 节点（3D-Pack）
```

本轮同时确认：**多视图卡在 `nvdiffrast`**（3D-Pack 的编译型 CUDA 依赖），
与之前的 `pytorch3d` 同类问题——Windows + torch 2.7 下这些扩展需要现场编译。

## v3.9.2 — 动画能力可用（2026-11-28）

- 从仓库备份恢复 5 个**预烘焙动作包**（52 骨 + 具名 Action）：walk 1–25 / run 1–19 /
  bow 1–90 / wave 1–65 / idle 1–25，Blender 逐个验证通过
- `capability_ui.do_motion` 改为**优先交付预烘焙动作包**，不再要求现场重定向
  （干净安装没有基础骨架工程，原先会直接报"缺基础骨架工程"）
- 没有动作包时回退「骨架工程 + BVH 现场重定向」
- 补 2 个测试（动作包优先、缺素材提示）

## v3.9.0 — 端到端实测后的安装级修复（2026-11-28）

在本机从"零模型"完整装了一遍、逐个模型跑通、做了一次模型修改，最后删干净。
实测记录见 `docs/E2E-FULL-REPORT-2026-11-28.md`（5 个图像模型 + 3 条 3D 路线 + 骨骼 + 修改测试）。

**最关键的一条：能力后端脚本进仓库**

骨骼 / 动画 / 精修 / 贴图的执行脚本原先只在被 `.gitignore` 排除的 `work/research/`，
干净安装的用户点「绑骨骼」只会看到「缺研究脚本」。现在源码收进 `tools/backends/`
（权重仍不进仓库），`resolve()` 优先用仓库副本、权重路径可配、缺权重给安装命令。

- `tools/backends/rig/auto_rig.py`（模板骨架，实测 53 s / 14 关节）
- `tools/backends/rig/run_riganything.py`（语义骨架）
- `tools/backends/precision/smoke_direct3d.py` + `flash_attn_compat.py`（V100 的 SDPA 兼容层）
- `tools/backends/motion/retarget_lib.py`（BVH 重定向）
- `tools/backends/texture/run_plane_paint.py`

**模型侧的三个坑**

1. Z-Image 工作流写死 GGUF 节点，干净装没有 GGUF 扩展 → 按后缀选 `UNETLoader`/`CLIPLoader`，`clip_type` 可配
2. `_build_flux2_workflow` 的 LoRA 字段指向不存在的文件 → 400；现在缺 LoRA 自动跳过
3. ComfyUI-GGUF 扩展缺 `gguf` 包 → 整个扩展 import 失败（只在启动日志里能看到）

**安装脚本**

- 镜像优先 + 单源 30 s 超时（github.com 直连现在会超时）
- 自动解析 `releases/latest`，不再写死版本
- 输出改 ASCII（PS 5.1 按 GBK 读 UTF-8 会花屏）

**下载器**

- 去掉稀疏预分配（它让"没下完也像下完了"），改按实际写入字节数校验
- 每 10 s 进度心跳
- 清单大小按 ±5% 容差判，HTML 错误页会被识别成失败

实测网络：同一镜像同一小时，21.7 GB 的 Qwen-Image 跑到 81 MB/s，19.2 GB 的 FLUX.2 只有 29 MB/s——
用户报"下不动"先换时间点重试，别急着判死刑。

## v3.8.9 — 全新安装实测修的四处（2026-11-28）

在本机（模型全删、无 ComfyUI/Ollama）按用户姿势真跑了一遍 `install.ps1`：

**跑通的**：解析到 v3.8.8 → 镜像下载 3.96 MB → 解压 → pip 依赖 → doctor 自动建目录/补配置 → 9/10

**修掉的**

1. **install.ps1 死等 GitHub**：第一源是 github.com，直连超时要等 180 s 才回落。
   现在镜像优先（gh-proxy → ghfast → github），每个源 30 s 超时。
2. **install.ps1 版本写死 v3.8.4**：装完是旧版。现在先解析 `releases/latest` 的 tag，
   解析不到才用 pin。
3. **占位符被报成"目录不存在"**：`config.example.json` 里写 `${COMFYUI_DIR}`，
   doctor 直接判它不存在，新手第一眼以为配错了。现在识别为"还没配置"并给出
   `bootstrap_models.py --only core` 的具体命令。
4. **零模型启动时白折腾**：会先"卸载 Ollama"再"启动 Strata"，两条报错吓人。
   新增 `agent.provider_available()`，provider 用不了就一行日志跳过预热。

另外 `config.example.json` 的默认 provider 从 `strata` 改成 `remote`
（远程 OpenAI 兼容，没配就自动降级规则模板），不再假设装的人有本地大模型。

**测试**：新增 2 个（占位符识别、provider 不可用快速返回），全量 pytest 通过。

## v3.8.8 — 视觉系统 v2 整体重建（2026-11-27）

不再打补丁，重建一套设计系统 `ui/forgeform.css`（creative.css 只留结构基座）：

**token 化**：颜色/间距/圆角/阴影/字阶全部收进 `:root`，深色默认 + 浅色换值；
全站只引用 token，组件不再各写一套颜色。

**"贴图"用 CSS 生成，不加载图片**：
- 双层径向光晕（violet / cyan，饱和度压低）
- 24px 细网格 + 顶部径向 mask（本项目的"工程感"材质）
- 顶部 2px 渐变品牌线

**组件统一**：顶栏毛玻璃、对话气泡（用户侧渐变）、输入框聚焦环、发送/生成按钮
渐变+轻投影、精度档 pill、3D 查看器内发光、右栏卡片、产物库条目（悬停右移 2px）、
滚动条细化；动效只动 `transform/opacity`，不碰 `background-position`。

**图标统一**：侧栏链路进度从 emoji 换成几何字形（◐ 图片 / ◈ 选图 / ◇ 3D / ▤ STL），
与产物库同一组（◇◈✦◐⋔▶）。

**响应式**：>1200 三列 / 1200–860 两列（产物库折到下方）/ <860 单列。

截图：`docs/assets/ui-v2-wide.png`、`ui-v2-mid.png`。

## v3.8.7 — 三列布局 + 左侧产物库 + 界面精简（2026-11-27）

**① 左侧常驻「产物库」**（`backend/asset_ui.py`）
- 紧凑列表：类型色条 + 名称 + 类型/大小/指标（面数·水密·关节·贴图·动作）
- 「选择产物 → 打开」直接进 3D 查看器；「刷新」与接口 `/asset_refresh` `/asset_open`
- 1200px 以下自动折到中间下方，避免三列挤压

**② 界面精简**
- 去掉「南航文创工作台」——首屏不再堆三个折叠面板（模块保留给 CLI/脚本）
- 五项能力工作台从**对话上方**挪到**主区下方**（产物已经进左列，不需要两处入口）
- 右栏「模型详情」收进 `<details>`，默认折叠（原来一大段厂商/量化/许可把侧栏拉到很长）
- 「修改图片」按钮不再竖排换行（原按钮文字被挤成两行）

**③ 装饰统一**
- 产物库图标换成同一组几何字形（◇ 模型 / ◈ 多视图 / ✦ 精修 / ◐ 贴图 / ⋔ 骨骼 / ▶ 动画），
  不再混用 emoji；颜色沿用项目主色 violet，类型色只做细边条，不加投影
- 卡片/分组样式与现有 `--ff-*` 变量、深浅色主题一致

**测试**：新增 2 个（产物库三种渲染、布局含左列且无文创面板），
全量 pytest 通过，`verify.py` 152/152。

## v3.8.6 — 并行下载与并行配置（2026-11-27）

装模型时原来是一个个下、单连接：国内到 HF 只有 1–2 MB/s，几个大文件排着队。

**① `backend/downloader.py`（并行下载引擎）**
- **多文件并发**（默认 8 文件）
- **单文件多段**（默认 8 连接，走 Range 分段并发写同一文件）
- 镜像回落（ModelScope 优先 → hf-mirror → gh-proxy）、`.part` 断点续传、大小/哈希校验
- 先写 `.part`，校验过才改名 —— 半成品永远不会冒充成品

**本机实测**

| 场景 | 结果 |
|---|---|
| 6 文件串行单连接（限速服务器） | 24.9 s |
| 6 文件 × 4 连接 | **4.3 s（5.8×）** |
| 单文件 128 MB 单连接 | 33.2 s / 3.9 MB/s |
| 单文件 128 MB × 4 连接 | **8.6 s / 14.8 MB/s（3.8×）** |
| hf-mirror 4 段 | 1.2 MB/s |
| ModelScope 4 段 | **4.2 MB/s** → 设为首选 |

**② `tools/bootstrap_models.py`（并行配置）**
四条互不依赖的线同时推进：下载权重、解压 ComfyUI、clone 3D-Pack、pip 装铸想依赖；
之后才 pip 装 ComfyUI 依赖 → 写 config → 体检。`--only core|paint|mv|refine|rig|all`，
`--dry-run` 先看计划，权重清单的 URL 全部 HEAD 校验过（修掉了 Direct3D/RigAnything 的 401）。

**③ 安全阀**
镜像返回 200 的 HTML 错误页是最常见的坑 —— 大小差太多直接判失败换镜像；
`exact_size` 可开逐字节严格模式。

**测试**：新增 3 个（并行+分段、跳过已存在与大小校验、套件覆盖），
全量 pytest 通过，`verify.py` 152/152。

## v3.8.5 — 清空本地模型后的"零模型可用"与技能包（2026-11-27）

本机删除了 ComfyUI（341.9 GB）、comfy312、铸想 models（23.9 GB）、研究权重（16.7 GB）、
`D:\models`（31.2 GB）、Ollama（模型 42.2 GB + 程序 5.9 GB）、HF 缓存（4.8 GB）——**约 477 GB**。
清单见 `docs/LOCAL-MODELS-INVENTORY.md`。目标：验证"从零安装"的真实体验。

**① 零模型也能启动（实测）**
`doctor` 8/10：明确报「ComfyUI 目录不存在」「3D 权重 0/2」；`app.py` 正常开到 7860，
对话返回规则模板（`尺寸：90.0mm · 模型：qwen21_ref`），出图/建模报缺什么，不崩。

**② 远程对话通道**（`describer._call_remote`）
`agent.provider = remote` → 走 `models.llm.remote`（OpenAI 兼容 `/chat/completions`，
密钥从环境变量或 `.secrets` 读，绝不写进 config）。远程不通自动回落本地/模板。

**③ 技能包**（`skills/forgeform/SKILL.md` v3.8.4 + `backend/skills.py`）
- 技能文档重写：13 行「能力速查」表（做什么/怎么做/耗时/依赖），覆盖出图、单图与多视图建模、
  贴图、骨骼两档、动画、精修、STL 导出、资产、体检、上报
- 加载器只把速查段（703 字）注入 agent prompt（整篇 4 KB 会让 3B 小模型变慢），
  带 mtime 缓存，改文件自动失效
- 实测 prompt 里能看到「绑骨骼/精修/我的资产」等动作提示

**④ 从零安装文档** `docs/INSTALL-FROM-SCRATCH.md`
三种对话模型选型（远程 / qwen2.5:3b 冷启 12.2 s / 不装）、ComfyUI 便携版与 V100 启动参数、
3D-Pack 权重放置、贴图的两个坑、每步自检命令、已知卡点表。

**⑤ 盘点工具** `tools/inventory_models.py`
列出 9 个目标目录的占用与 >200 MB 权重清单、Ollama 模型表，输出 JSON。

**测试**：新增 4 个（技能加载与缓存失效、远程通道未配置时不抛、盘点覆盖范围），
全量 pytest 通过，`verify.py` 152/152。

## v3.8.4 — 对话直达能力 / 资产库 / 一键开始 / 问题上报（2026-11-27）

**① 对话直达能力**（`backend/capability_router.py`）
在对话框里说「给它绑骨骼 / 上个色 / 精修一下 / 做个走路动画」直接干活，不走 LLM 绕圈。
- 识别：能力词 + **必须有产物**；「做一个会走路的机器人」「设计一个杯子」不会被抢
- 参数从话里捞：`精修 15 步`、`用 RigAnything 绑骨骼`、`让它跑起来`
- 跑完把产物路径、面数/水密/关节数、资产编号直接回在对话里

**② 资产库**（`backend/assets.py`）
- 统一存放 `outputs/assets/<kind>/`，索引 `index.json`
- **同内容去重**（sha256），删除同时清文件和索引
- 容量上限 8 GB（`FORGEFORM_ASSET_MAX_BYTES` 可改），超了按时间淘汰最旧的
- 界面「🛠 能力工作台 → ⑥ 我的资产」按类型/时间列出，带指标
- 实测：12 件归档 + 1 件对话产物 = 13 件 / 240.7 MB

**③ 一键开始**（`一键开始.ps1`）
找 Python（PATH + 常见安装目录）→ `doctor --fix` → 启动。体检不过会**直接说缺什么**，
不会假装启动成功。`install.ps1` 也补了体检（版本从 v3.0.0 升到当前）。

**④ 问题上报**（`tools/doctor.py` / `tools/report.py`）
- `doctor`：10 项体检（Python/依赖/GPU/torch-CUDA/ComfyUI/配置/目录/磁盘/权重/端口），
  每项失败都给修复命令；`--fix` 自动建目录、补配置
- `report`：生成脱敏诊断包 zip（key/token/密码打码、家目录换 `~`、日志尾部，
  附 `capability-failures.jsonl`），本机实测零明文密钥
- `.github/ISSUE_TEMPLATE/bug_report.yml`：带"先跑 report.py"的引导
- `docs/QUICKSTART.md`：5 分钟上手，每步都有"怎么确认成功"

**测试**：新增 6 个（资产去重/删除、未知类型拒绝、路由命中与不抢、体检结构、
诊断包脱敏），全量 pytest 通过，`verify.py` 152/152。

## v3.8.3 — 五项能力接进界面 + 各路线成品总览（2026-11-27）

**能力工作台（界面）**：`backend/capability_ui.py`，在 app 里挂一个「🛠 能力工作台」折叠面板，
五个 Tab —— 骨骼绑定 / 贴图 PBR / 精修 / 多视图 / 动画。每页都有：输入 → 跑 → 3D 预览 → 下载 + 耗时日志。

- 全部调用**同一套产品入口**（`backend.rigging` / `tools/paint_asset.py` /
  `tools/asset_refine_rig.py` / `Pipeline.generate_3d_multiview` / `retarget_lib`），
  所以 UI 跑通 = CLI 跑通，不存在"两套实现"。
- 对外 API 名固定：`/cap_rig` `/cap_paint` `/cap_refine` `/cap_multiview` `/cap_motion`。

**实测（全部走 gradio 客户端真调 UI 按钮）**

| 能力 | 耗时 | 结果 |
|---|---|---|
| 骨骼·模板 | 45 s | 21 关节 |
| 精修 4 步 | 53 s | 小壳 712 → 1 块，1,715,294 面 |
| 多视图 | 6 s（缓存）/ 84 s 冷启 | 490,754 面，水密 |
| 动画 | 14 s | 穿地 0.000 mm |
| 贴图·快速档 | 471 s | 2 张贴图，峰值 9.65 GB |

**关键修复：UI 里跑 GPU 能力会 OOM**

预热把 Strata 125B（约 28 GB）驻进显存 → 只剩 1.8 GB，精修要 5 GB 直接 OOM。
主对话流程本来会 `_release_chat_gpu()`，能力面板绕过了那条路。
现在每个 GPU 重活入口先 `_free_gpu()`（chat 释放 + strata_stop + 卸载 tuned），模板档（CPU）不释放。

**新工具 `tools/collect_gallery.py`**：把所有生成路线的代表产物收进一个文件夹
（`D:\铸想模型总览`），统一命名 + 二进制体检（面数/水密/贴图/关节/动画）+ 三视角预览图 + `总览.md`。
实测 12/12 收齐。

**测试**：新增 3 个（面板五 Tab 与接口名 / 重活前释放显存 / 总览覆盖每条路线），
全量 pytest 通过，`verify.py` 152/152。

## v3.8.1 — 贴图产品入口 + 精修自动过滤（2026-11-27）

**新增 `tools/paint_asset.py`**：五项能力里最后缺的那个产品入口。

- `paint(mesh, image, out, texture=2048, view=512, steps=20, fast=False)`
- 提交前自检四个环境坑（节点包 / 权重目录完整性 / tokenizer 同源 / 枚举值），不通过就立刻返回
- 产物用二进制校验（GLB 里必须真有 textures + UV + PBR），不信文件大小
- 实测（plane_21.stl，406k 面）：
  - **完整档 6 视角/12 步/1024²：1236 s，峰值 10.7 GB** —— 涂装正确
  - **快速档 `--fast` 4 视角/8 步：458 s，峰值 9.7 GB** —— 只适合预览（atlas 发噪）

**`refine()` 自动过小壳过滤**：Direct3D-V3 精修产物天然带碎壳
（实测 713 个连通块，712 个 <100 面），原来是验证时手动清，现在 refine 返回前自动清
（713 → 1，面数 1,727,578 → 1,715,294，仍水密）。

**修复**：`refine()` 现在接受 str 路径（CLI 传的就是 str，之前会 `AttributeError`）。

**测试**：新增 3 个（贴图工作流形状 / 参数校验 / refine 容错），全量通过，`verify.py` 152/152。

## v3.0.0 — 首次开源

**流程**

- 对话式工作流：需求 → 出图 → 确认 → 建模 → 导出 STL，全程本地推理
- 多对话组隔离，每组一次建模；项目归档与恢复
- 出图后自动建模（`autopilot`，5 秒延迟，可关可取消）
- 逆向入口：上传视频抽帧建模、上传 GLB 直接转 STL
- 按钮按阶段显隐（phase → `_buttons_for_phase`），不适用阶段也会给重试出口

**模型**

- 出图：Qwen-Image-2.1（默认）、FLUX.1-dev FP8、FLUX.2 Klein/Dev、Z-Image Turbo，可按 `stages.image.default_model` 切换
- 视频：MiniMax H3 Ref2VA（首尾帧引导 + Turbo LoRA）
- 3D：Hunyuan3D 2.1（默认）、Hunyuan3D V2 多视图、TripoSplat，四档后端
- 对话：任意 OpenAI 兼容本地端点（实测 Qwen3.8-Flash-Next 125B）、Ollama，或纯规则模式

**工程**

- `backend/env.py` 统一路径：clone 到任何目录都能跑，外部依赖走环境变量
- 显存仲裁：对话 / 出图 / 建模 / 视频分时占用，切换前主动卸载
- 水密闸门：pymeshlab 修完之后按 `is_watertight` 复检边界边，不合格再走 pymeshfix
- 172 个流程契约测试，不依赖 GPU 和 ComfyUI
- `tools/verify.py` 作为权威验证入口
- 开机自检：目录、端口、依赖、服务状态，能修的自己修

**文档与协作**

- `README.md`：使用边界、按显存分档的推荐配置、实测耗时表
- `docs/CONFIG.md`：字段说明 + 三套开箱配置 + 换模型的完整步骤
- `docs/ARCHITECTURE.md`：模块职责、三个核心机制、测试策略
- `docs/showcase/`：作品展示页，数据来自真实运行记录
- `skills/forgeform/SKILL.md`：符合 Agent Skills 标准的技能文件，教会 agent 安装、使用、换模型、排错
- `CONTRIBUTING.md` / `SECURITY.md` / `NOTICE` / CI workflow

**许可**

- 采用 **AGPL-3.0**。原因不是偏好，是依赖决定的：水密修复用了 `pymeshfix`（AGPL-3.0）
  和 `pymeshlab`（GPL-3.0），链入 copyleft 的程序只能同样 copyleft。
  想闭源商用的做法在 README「许可证」一节写了。
- 用它产出的模型与打印件归使用者，不受 AGPL 约束。

**平台**

- Windows 优先（PowerShell 启动脚本、Bambu 打印）
- 单卡/双卡自适应启动 ComfyUI
- 拓竹打印机局域网发现 + 直发（可选依赖 bambu-cli）

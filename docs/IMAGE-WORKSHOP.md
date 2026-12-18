# 图片工坊（P0-1）—— 抠图 / 换背景 / 局部重绘·消除

> 2026-12-18，v5.23.0。位置：旧「创作空间」→ 右侧 **参考图修改** 折叠面板内新增「图片工坊」区块（不换 UI、不新增独立页面）。
> 参考：ComfyUI（工作流/节点/BiRefNet/InpaintModelConditioning）+ 国内商业化软件（即梦/万相/美图/稿定的抠图、换背景、消除、局部重绘）。

## 用法

1. 打开 `http://127.0.0.1:7860/`，展开右侧「参考图修改」。
2. 在「图片工坊」里上传原图（或在对话里已有参考图/选中图可省略上传）：
   - **抠图（透明底 PNG）**：直接点「执行图片工坊」→ 输出透明 PNG（下载）+ 白底预览；已自动设为当前参考图，可直接点「生成 3D」。
   - **换背景**：选「换背景」→ 选背景颜色或上传背景图（可选）→ 执行 → 输出合成图并设为参考图。
   - **局部重绘 / 消除**：选「局部重绘 / 消除」→ 在图上用红色笔刷涂抹要改的区域（工具栏可调笔刷/橡皮/撤销）→ 在「修改 / 消除内容」写要求；**留空 = 消除涂抹区域** → 执行。
3. 结果会写入当前项目（`projects/<folder>/candidates/shop_*.png`），同时进入资产库、对话和当前参考图；可继续「生成 3D」或再改。

### 高清放大（×4，2026-12-18 新增，v5.29.0）

- 入口：图片工坊模式选 **高清放大（×4）**（用上传原图或当前选中图）；或对话 `把当前参考图高清放大` / `放大到 2K` / `放大到 4K`；或「一键处理当前模型 → 高清放大（当前参考图）」。
- 权重：`D:\ComfyUI-New\models\upscale_models\RealESRGAN_x4plus.pth`（64MB，来自 hf-mirror，sha256 `4FA0D3…`）；ComfyUI 原生节点
  `UpscaleModelLoader → ImageUpscaleWithModel`（不是重绘，不改变内容）。
- 实测（V100）：512×512 → 2048×2048，**4.17s**（对话路径 3.84s；输出 3.6MB PNG）；1024 输入 4× 后按 `max_side` LANCZOS 回缩（默认 2048；对话 4K 可到 4096）。
- 说明：高清放大不会补出不存在的内容（是老照片修复/纹理/打印放大向）；模型/人物细节会变平滑；不替代重绘。

## 实测（2026-12-18，V100 32GB，ComfyUI 8188）

| 操作 | 耗时 | 显存 | 结果 |
|---|---|---|---|
| 抠图（BiRefNet，1024²） | 3.1s（冷启动 6.2s） | ~4.6GB | RGBA 透明，发丝/领口干净；alpha 38.8% |
| 高清放大（RealESRGAN ×4，512²→2048²） | 4.17s（对话 3.84s） | 小（未单测峰值） | 2048² PNG 3.6MB；边缘/发丝干净；不改变内容 |
| 换背景（抠图 + PIL 纯色/图片封面裁切） | +0.1s | CPU | 干净、无锯齿；纯色/上传图均可 |
| 局部重绘（Z-Image 8 步 + masked inpaint） | 18.6–31.5s | ~16.7GB | 掩码内按提示改（如衣服变金色纹理）；掩码外保留 |
| 消除（同工作流，留空 prompt） | 31.3s | ~17.8GB | 可去掉涂抹物；对齐掩码后有效 |
| 换背景（生成式，BiRefNet 背景 mask + Z-Image） | 31.3s | ~16.8GB | 可生成背景，但边缘有锯齿/不无缝 → 不如 CPU 合成，未默认启用 |

- 6GB 笔记本：抠图/换背景可试（BiRefNet 4.6GB）；局部重绘峰值 ~17GB → 仅 V100/≥16GB 服务器（UI 已标注）。
- 视频：本机 ComfyUI 无视频权重（H3 文件缺），不在本轮；见 `creation/10-comfyui-bench.md`。
- 高清放大/人脸修复：无模型；P1（见 roadmap）。

## 实现与修复

- 新增 `backend/image_workshop.py`：
  - `cutout()`：ComfyUI `LoadImage → LoadBackgroundRemovalModel(birefnet) → RemoveBackground → InvertMask → JoinImageWithAlpha → SaveImage`。
  - `build_zimage_inpaint_workflow()`：**绕过 `ComfyUIClient.build_workflow('image')` 的 z_image/sdxl 忽略 mask 的 bug**（z_image 原分支连 init_image 都不读 → 变成纯文生图）；复用 `_build_zimage_workflow` 的 loader 链，替换为 `LoadImage(src)+LoadImage(mask)+ImageToMask+InpaintModelConditioning`，KSampler `denoise=1.0`。
  - 遮罩预处理：阈值 >64、`MaxFilter(15)` 膨胀（默认约 7px；不膨胀会残留涂抹边缘）；尺寸 ≤1024 且对齐 8 的倍数。
  - `replace_background()`：PIL 合成纯色/背景图（cover 裁切）；`white_preview()`。
- `ui/layout.py`：「参考图修改」内新增 ImageEditor（原图+涂抹）、模式单选、提示词、背景色/背景图、执行/结果/下载/状态。
- `app.py`：`_ws_editor_inputs()`（解析 ImageEditor numpy 返回值 → 原图+遮罩；无上传回退当前参考图）、`on_image_workshop()`（三模式、写回当前组、`_select_prepared_reference` 预处理、`register_image`、对话/项目保存）；事件 `ws_run.click`。
- `ui/image_workshop.css`：新控件压回旧创作空间墨绿/深色，不露出 Gradio 默认紫；只作用于 `.reference-panel`。旧 UI 文件与旧组件不变。

## 边界（如实）

- 局部重绘用 Z-Image（无专用 inpaint 模型）：掩码内改动偏温和（实测显著变化像素仅约 2.7%–19%），复杂重绘/精细文字可能不到位；**消除**在掩码对齐时可用；需要更强效果可后续接 FLUX（161s/24.6GB/83°C，太慢太热）或云 API opt-in。
- 重绘区域边界是硬边（未做羽化）；可后续加羽化/边缘融合。
- 换背景默认 CPU 合成；AI 生成式换背景有锯齿，不默认。
- 抠图/重绘都会把结果设为当前参考图；旧 `按描述改图`（整图重绘）仍保留。
- 仅本机 `127.0.0.1:7860`；6GB 仅抠图/换背景。

## 测试与验证

- `tests/test_image_workshop.py`：6 单测（遮罩膨胀/尺寸对齐、抠图工作流、Z-Image masked 工作流接线、换背景纯色/图片、颜色解析）+ 1 可选真机（`RUN_IMAGE_WORKSHOP_LIVE=1`）。
- 真机：`D:\myagent\.tmp_creation\p0img\probe_live.py`（cutout 0.6–3.1s、bg、inpaint 30.6s）；`probe_handler.py`（Gradio handler 三模式 18 输出/state/候选/对话正常）；`ui_e2e.mjs`（Edge headless+CDP：ImageEditor 上传 → 点执行 → 抠图完成 3.1s → 结果/下载/对话/候选项，true；截图 `outputs/audit/2026-12-18/p0a-shots/70-image-workshop-ui.png`）。
- 全量 pytest：见发布记录。

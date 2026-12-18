# ComfyUI 工作流 JSON：导出与运行（P1，v5.32.0）

> 入口：旧「创作空间」→ 更多工具 → 能力工作台 → **⑧ ComfyUI 工作流**（高级）。
> 参考 ComfyUI「模板即 JSON / API 格式」：把本机模板工作流导出给 ComfyUI，也可把 ComfyUI 导出的 API 工作流拿回来在本机跑。

## 能做什么

1. **导出**（ComfyUI API 格式 JSON，可直接拖进 ComfyUI / 或在本页运行）：
   - 抠图（BiRefNet）：6 节点 `LoadImage → LoadBackgroundRemovalModel → RemoveBackground → InvertMask → JoinImageWithAlpha → SaveImage`；
   - 高清放大（RealESRGAN ×4）：5 节点 `LoadImage → UpscaleModelLoader → ImageUpscaleWithModel → SaveImage`；
   - Z-Image 文生图：10 节点 / 9 类（按当前 config 的 z_image 模型与提示词生成，可改提示词）。
2. **运行导入的工作流**：上传 ComfyUI 的 **API 格式 JSON**（ComfyUI 里 `Save (API Format)`；UI 格式不支持）：
   - 若工作流含 `LoadImage`：自动上传输入图并**只替换第一个 LoadImage**（其它 LoadImage 如 mask 保持原样）；
   - 提交本机 8188，取回图片输出；输出保存到 `outputs/workflows/runs/`；可下载；
   - 可填 `SaveImage` 前缀（`ff_wf`）；当前仅支持**图片输出**工作流；3D/视频输出未接。
3. 只运行你信任的本地工作流（ComfyUI 自定义节点可能执行本机代码）；上传的 JSON 仅在本地使用。

## 实测（2026-12-18）

- 导出：cutout 6 节点、upscale 5 节点、image 10 节点/9 类；真浏览器（开发 7875，Edge/CDP）：能力工作台 ⑧ 选中 → 点「运行 / 导出」→ 导出 `outputs/workflows/comfy_cutout_*.json`（0.9KB）并可下载；截图 `160-comfy-workflow-ui.png`。
- 运行（真机）：导入导出的 cutout 工作流 + 人像输入 → **3.83s**，6 节点、替换第一个 LoadImage；输出 `161-workflow-run-cutout.png`；
  导入 upscale 工作流 + 512 图 → **3.79s**，输出 2048×2048 `162-workflow-run-upscale.png`；`163-comfy-image-workflow.json` 为 10 节点文生图导出样本。
- 单测 `tests/test_comfy_workflow.py` 5 passed（导出结构、规范化/校验、首 LoadImage 替换、错误路径、Z-Image 导出+保存/缺图报错）；全量见发布记录。
- 2.5D 表情变化探索（未采用）：Z-Image masked inpaint 对整脸重绘会换人/换发型（denoise 1.0 / 0.55 均如此，实测 `shock*.png`），
  不适合做「同人表情变化」；需 52 blendshape/面捕或 LivePortrait 类方案，留 P1 余下（文档记录，未上线）。

## 边界

- 只支持 ComfyUI **API 格式**（不是 UI workflow JSON）；只支持图片输出；只替换第一个 LoadImage；不自动安装缺失节点/模型。
- 导出是快照（模型名/提示词写入 JSON）；模型/权重缺失时 ComfyUI 会报错，本页把错误显示为「工作流失败」。
- 工作流运行占用本机 GPU（与其它生成互斥）；长工作流注意超时（默认 420s）。
- 不代管 ComfyUI 队列/取消；不校验节点安全性。

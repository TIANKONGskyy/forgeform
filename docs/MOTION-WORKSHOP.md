# 动作工坊（Motion Workshop）

Studio 7861 左侧导航「动作工坊」→ iframe `/perform/index.html`（v5.14.0 起）。
全部静态资源在 `ui/perform/`（约 38MB），随安装包分发；**不联网、不上传视频/摄像头画面**。

## 使用

1. **导入 GLB 模型**：选择本地 GLB（仅内嵌资源，拒绝外部 URI）。
   - 已有骨架：直接沿用；无骨架：按「人形 / 摆件」模板自动绑定。
   - 可在「骨架绑定」里切换 Y/Z 轴朝上并重新绑定。
2. **环绕贴图**（可选）：上传正面参考图 PNG/JPG；自动去边框白底，按模型高度轮廓环绕展开到侧/背面；
   「恢复原材质」可回到导入时材质。
3. **动作追踪**：
   - 有摄像头：点「开启手势与面部追踪」；或点「从本地视频追踪」选 MP4/WebM。
   - 追踪中可点「录制动作」；视频/摄像头结束时自动完成录制。
   - 「校准正脸」把当前头部角度设为中位；「动作幅度」调节增益。
4. **回放/导出**：录制后「回放」；「导出绑定 GLB」下载当前材质/蒙皮/最近一段动作（最多约 60 秒）。
   - 导出文件名为 `铸想-动作.glb`，含 skin、动画与贴图（若已应用）。

## 结构

| 文件 | 作用 |
|---|---|
| `index.html` | 页面 + CSP；importmap 指向本地 three |
| `stage.js` | 场景、模型导入、绑定、贴图、录制/回放/导出、追踪编排 |
| `track.js` | Web Worker：MediaPipe HandLandmarker + FaceLandmarker（CPU/WASM 本地） |
| `rig.js` | 骨架模板、自动权重、人形/摆件绑定、抬手权重约束 |
| `wrap.js` | 按高度轮廓估算截面、环绕展开/atlas |
| `matte.js` | 只去除与边框连通的背景，保留主体白色细节 |
| `three*.js`、`loaders/`、`exporters/`、`controls/`、`utils/`、`mp/` | 本地依赖与模型（three.js + MediaPipe） |

Studio 侧：

- `backend/studio.py`：`GET /perform/...` 仅允许 `.js/.html/.css/.task/.wasm`，`resolve()` 后必须位于 `ui/perform` 内；`.wasm/.task` 使用正确 MIME。
- `ui/studio.html`：导航项 + `#perform-frame`（`allow="camera"`）。
- `ui/studio.js`：进入页面才加载 iframe；离开时 `postMessage('stop-stage')` 停止摄像头/Worker；深链 `#perform`。
- `tools/skeleton_skin.py`：保留内嵌贴图/UV，修复 accessor 索引与 glTF binary blob（供绑定导出复用）。

## 验证（2026-12-16）

- 真人视频（本地 `D:\Desktop-Archive\dance-mam2.mp4` 裁切单人 22s 片段）：
  **154 帧，面部 136 帧，手势 87 帧**；录制/回放可导出。
- 8s 片段：24 帧、手势 10；导出 GLB 4.08MB：1 skin、1 animation（5 channels）、1 image/texture。
- 图库 3 模型：`outputs/gallery-1216/`；GLB 84,996 / 79,922 / 85,000 面；STL 均最长边 80mm、水密、单连通。
- `tests/test_skin_texture_preservation.py` + `test_skeleton_skin.py` 等 49 passed；全量见发布记录。
- `/perform/` 路径越界（原始 `../`、`%2e%2e`、`..%5c`）均 404；`.wasm` 返回 `application/wasm`。

## 已知限制

- 快速挥手、遮挡或人脸太小（多人全身画面）时可能丢失追踪；建议裁切单人上半身或靠近镜头。
- 单张正面图的背面纹理为估算；侧/背面细节不如正面。复杂模型仍需人工检查。
- 当前侧重头部、双臂、手腕和下颌；不支持逐指手势、完整全身/腿部动作捕捉。
- 导出动作 GLB 用于预览/演示；3D 打印仍走 GLB→STL 导出（水密/尺寸/壁厚检查）。
- 本机无实体摄像头；摄像头入口已用 Edge 虚拟摄像头（`--use-fake-device-for-media-stream` + y4m）
  验证：面部可检出、可录制 9.1s 片段并回放；实体摄像头/真人对镜仍未测试。视频文件入口已实测。
- `ui/perform` 约 38MB，安装包随之增大；不依赖网络。

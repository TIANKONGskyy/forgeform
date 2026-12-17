# 视频转 3D 高斯（Gaussian Splatting）：物体 / 场景

v5.16.0 起，Studio 左侧「视频转 3D 高斯」= `/perform/gaussian.html` + `backend/gs_*.py`。
本地视频 → 相机位姿 → 多视角深度 → 可微高斯优化 → 交互式 WebGL 预览 / PLY / SPLAT 导出。
全程本机，无网络上传；不依赖旧 `D:\gaussian-splatting`（CUDA rasterizer）或 Docker。

> 说明：本机 V100（TCC）没有可用的 3DGS CUDA 扩展/Docker GPU，因此训练器是自研 PyTorch 可微高斯渲染：
> **物体模式**用 OpenCV 短基线位姿 + 多视角深度（快，1–12 秒）；**场景模式（v5.18.0）**用 COLMAP CPU
> 做多帧 SfM 位姿/稀疏点 + 多视角深度，适合 8–60 秒、较大空间的镜头。两者都不是 Remy 商业级云 3DGS，
> 未拍到的背面/大角度外沿会缺失，动态主体会重影。

## 场景模式（v5.18.0）

- 入口：高斯页「重建模式」选「场景（多帧 + COLMAP · 慢）」，选 8–60 秒视频，设置起点/时长/质量。
- 流程：ffmpeg 抽 40/60/80 帧（fast/fine/pro）→ COLMAP 4.2.1 **CPU** 特征/序列匹配/增量 SfM →
  读取相机位姿 + 稀疏点 → 归一化（参考相机深度≈1）→ ForgeForm 多视角深度 12 锚点 + 两阶段训练 →
  PLY/SPLAT/预览/参考图；`report.json` 记录 `mode=scene` 与 `scene` 元数据。
- 实测（本机 V100，`VID_20260803_223735.mp4` 桌面/花/背景房间，竖屏 4K）：
  - 场景 fast：12s/40 帧；COLMAP 40/40 注册、13,613 点、0.71px，约 2.6 min；训练约 20s；
    **148,964 高斯 / 留出 PSNR 20.15 dB**；12s 弧段短，±40° 未覆盖 60%/77%；
  - 场景 fine：24s/60 帧；COLMAP 60/60 注册、14,032 点、0.72px，约 7.6 min；训练 44.1s；
    **386,144 高斯 / 25.0MB PLY / 留出 PSNR 21.37 dB**；±40° 未覆盖 2.51%/2.93%。
- 首次场景任务会自动下载 COLMAP runtime（约 106MB，缓存 `runtime/engines/colmap`），也可 `FF_COLMAP`
  指向已有 `colmap.exe`；之后离线可用。
- 为什么不用 Brush/OOOSplat：本机 V100 是 TCC，Vulkan 初始化失败，Brush 回退 CPU 后 shader 缺 subgroup，
  无法训练；纯 PyTorch 的 3D-Gaussian-Splatting-Reconstruction 30 帧/120 epoch 超过 10 分钟，场景太慢。
  完整对比与 Remy（KIRI）调研见 [SCENE-3DGS-RESEARCH.md](SCENE-3DGS-RESEARCH.md)。
- 边界：COLMAP 位姿/尺度非米制；需要连续慢速、有重叠的镜头；纯色/反光/运动模糊/人物走动会失败或重影；
  场景 fast/fine/pro 约 4/9/15 分钟，慢是预期，不是卡死；更高质量/速度下一步可把训练器换 gsplat 或支持 Vulkan 的 GPU。

## 与铸想能力结合（v5.17.0）

3D 高斯不再是一个孤立工具，已接入铸想的模型、对话和作品库：

1. **模型 → 高斯**：高斯页「01 从铸想模型生成」选本机 GLB（铸想导出的摆件/模型）→ 本机 Three.js
   直接渲染约 **120° 环绕 WebM**（5 秒/30fps，640×640，无需用户拍摄）→ 自动交给高斯重建。
   实测猫头鹰 GLB：55.6s、221,536 高斯、13 机位、留出 PSNR 29.73 dB；相机轨迹只覆盖 120°，
   ±40° 外沿空洞约 20%，适用于"已有模型快速高斯化/做可旋转预览"。
2. **对话 / Agent**：新增工具 `gaussian_rebuild{path,start,duration,quality}`、`gaussian_list{limit}`。
   在对话里说「把 D:\...\flowers.mp4 转成 3D 高斯，精细档，4 秒」会走确定性路由后台开始任务；
   「看看最近的高斯作品」返回结果/查看链接；能力目录新增「3D 高斯」分组。Agent API 用 `mode=auto`
   同样走这条路由。
3. **作品库**：`outputs/gaussian` 的结果会以卡片出现在作品库（预览/高斯数/PSNR/PLY/SPLAT/参考图），
   点「交互预览」打开 `#gaussian?id=<结果ID>`；高斯页支持 `?id=` 直达指定结果，Studio 深链会透传。
4. **兼容 MediaRecorder WebM**：浏览器录制的 WebM 在 OpenCV 里会报 fps=1000、帧数异常；提取器检测到
   非标准时长/帧率时改为整段解码并均匀采样 29 帧（WebM 的 start/duration 以整段为准）。

## 使用

1. 左侧选择「视频转 3D 高斯」。
   - 已有 GLB：直接在「01 从铸想模型生成」选模型 → 渲染环绕视频并重建。
2. 选本机视频（MP4/MOV/WebM/M4V，≤2 GB，长边 ≤4K），设置起点（秒）和时长。
   - 物体模式 1–12 秒（建议 4–8 秒，镜头缓慢横移或环绕**静止**主体）；场景模式 8–60 秒（建议 15–30 秒，
     镜头缓慢平移/环视、保持重叠，拍两圈补死角）。固定机位、纯转动、切镜、主体自己运动容易失败或有重影。
3. 选质量档：
   - 物体快速：GPU 长边 320 / 240 步；CPU 160 / 90 步；
   - 物体精细/超清：长边 768/1024，CUDA，两阶段（340+950 / 480+1650 步）；
   - 场景快速/精细/超清：40/60/80 帧；训练长边 512/768/1024，240+500 / 340+950 / 480+1650 步。
4. 开始重建；可取消；任务/历史在右侧；结果保留最近 24 项（`outputs/gaussian/<时间戳-哈希>/`）。
5. 预览：拖动旋转、滚轮缩放、滑动机位；「预览补缝」用较宽低透明度高斯填补细缝（**只影响预览**，
   不改导出数据）；「完整场景 / 原画幅」切换构图；「原图对照」显示未参与渲染的参考机位原始帧，
   拖动/滑动机位或点「返回重建」退出对照。
6. 导出：`scene.ply`（3DGS 兼容属性 17 列）、`scene.splat`（32 字节/高斯）、`reference.jpg`、`report.json`。

## 算法流水线

| 阶段 | 实现 | 文件 |
|---|---|---|
| 抽帧/校验 | 本地容器头校验；1–12s；最多 29 帧；长边 ≤4K；有效帧 ≥10 | `gs_reconstruct.extract` |
| 场景抽帧 | ffmpeg 按 40/60/80 帧均匀抽取（处理手机旋转）；OpenCV 兜底 | `gs_scene.extract_frames` |
| 场景位姿 | COLMAP 4.2.1 CPU：SIFT → 序列匹配（overlap 12）→ 增量 SfM → TXT；60 帧约 7.6min | `gs_scene.run_colmap` / `parse_model` |
| 位姿 | Good Features + LK 光流；本质矩阵/PnP；剔除纯旋转/平面平移；鲁棒多射线重三角化 + PnP 精化 | `gs_reconstruct.poses`、`gs_depth.refine` |
| 多视角深度 | 邻近平移相机 plane-sweep + 稀疏地标深度先验；12 个锚点视角（ref、首尾、9 个均匀内点）遮挡补点 | `gs_depth.multi_seed`、`depth_map` |
| 高斯初始化 | 每个锚点独立深度；父高斯 2×2 细分（约 20–30 万）；各向异性 3D 协方差；尺度/不透明度/颜色可训练 | `gs_reconstruct.train` |
| 两阶段训练（精细/超清） | 先低分辨率全画幅几何预热，再高分辨率 224 瓦片训练 + 边缘 TV 正则；反传经过投影/协方差/alpha 合成 | `render` / `train` |
| 评估 | 留出机位（每 6 帧取 1，不含参考帧）PSNR；±40° 未覆盖比例（不透明度累积，不含预览补缝） | `measure_gaps`、`score` |
| 导出 | PLY 17 属性；SPLAT 32 字节（位置/尺度/颜色/alpha/旋转占位） | `write_cloud` |
| 任务 | 单任务队列；上传→子进程训练→取消终止；历史校验；token 鉴权；临时视频删除 | `gs_jobs.py`、`backend/studio.py` |
| 预览 | WebGL2 点溅射；深度排序；各向异性 conic；补缝层；机位滑杆；参考原图对照 | `ui/perform/splat.js`、`gaussian.js` |

## 实测（2026-12-17，V100 32G）

三个本地实拍片段（`%USERPROFILE%\Downloads` 中的 VID/mmexport）：

| 场景 | 版本 | 训练尺寸 | 高斯数 | 留出 PSNR | PSNR@384 | 未覆盖 −40/−25/0/+25/+40° | 耗时 |
|---|---|---:|---:|---:|---:|---|---:|
| 桌面小船 | base | 384 | 72,285 | 23.83 | 23.83 | 15.7 / 5.7 / 0.3 / 11.6 / 23.8% | ~? |
| 桌面小船 | v3 | 768 | 285,428 | 24.89 | 25.26 | 14.5 / 7.2 / 0.0 / 9.2 / 19.6% | ~35s |
| 桌面小船 | **v4（当前）** | 768 | 300,340 | 25.04 | **25.41** | 14.7 / 7.2 / 0.0 / 8.9 / 19.1% | 42s |
| 桌面小船 | pro | 1024 | 540,964 | 24.62 | 25.30 | 14.8 / 7.3 / 0.0 / 9.0 / 18.9% | 69s |
| 机械臂工作台 | base | 384 | 56,934 | 24.81 | 24.81 | 17.4 / 6.7 / 0.0 / 10.6 / 20.9% | ~? |
| 机械臂工作台 | v3 | 768 | 199,740 | 24.01 | 24.64 | 10.7 / 4.0 / 0.1 / 7.6 / 15.3% | ~30s |
| 机械臂工作台 | **v4** | 768 | 207,976 | 24.06 | **24.71** | **8.6 / 3.4 / 0.2 / 5.8 / 12.9%** | 28s |
| 玫瑰花束 | base | 384 | 60,729 | 24.18 | 24.18 | 13.8 / 4.1 / 1.1 / 7.3 / 17.0% | ~? |
| 玫瑰花束 | v3 | 768 | 239,428 | 26.40 | 27.10 | 11.5 / 2.4 / 0.0 / 6.2 / 14.3% | ~33s |
| 玫瑰花束 | **v4** | 768 | 250,348 | 27.21 | **28.03** | 11.3 / 2.5 / 0.0 / 6.9 / 15.1% | 33s |

- v4 变更：多视角锚点从 9 → **12**（首尾 + ref + 9 个均匀内点），遮挡补点更密；未覆盖区域在
  小船 25–40°、工作台全部角度、花束 −40° 改善；花束 +40° 略回退 0.9 个百分点，PSNR 提升明显。
- **pro（1024）** 真实跑通：540,964 高斯、69s；PSNR@384 25.30 与 fine 25.41 接近，未覆盖 ±40° 略优，
  但体积/耗时约 2 倍，适合想要更细纹理时手动选择；默认仍推荐精细。
- **另外 4K 实拍花束验证**（`flowers.mp4` 4s，精细）：47.1s，241,936 高斯，留出 PSNR 20.8 dB；
  ±40° 未覆盖 17.3% / 13.1%；交互预览、补缝、原图对照、参考图下载均通过。
- 参考原图：训练参考帧（`report.reference`）保存为 `reference.jpg` 并可导出；UI「原图对照」。
  旧结果无该文件时 UI 自动隐藏对照，不会请求 404。
- 机械臂画面中手在移动，侧视仍有重影；这是动态主体 + 短基线导致的固有误差，非预览 bug。
- 未拍到的背面/±40° 外沿仍有残洞；预览补缝只做显示层，导出 PLY/SPLAT 保持重建数据真实。

## 已验证的交互与边界

- 真实 UI：上传 `flowers.mp4` → 精细重建 → 进度/历史 → 补缝预览 → 原图对照 → 导出参考原图（98,907 B）；
  无 pageerror；截图见 `outputs/audit/2026-12-17/gaussian-*.png`。
- 取消任务、损坏视频、静止画面、纯色/空白帧：对应明确提示；临时视频清理。
- 历史：最多 24 项；仅允许服务端白名单文件（scene.ply/scene.splat/preview.jpg/reference.jpg/report.json）。
- 安全：`/api/gaussian/*` 全部要求 `X-Studio-Token`；上传 ≤2GB；文件名/路径正则校验；结果目录越界拒绝；
  视频容器头校验（不接受 playlists/URL）；不访问网络；服务端不执行用户提供的代码。
- CUDA：精细/超清必须 CUDA；CPU 自动回退快速档（160/90 步）。V100 32G 实测无 OOM。
- 自动启动修复：打开高斯页时不再自动拉起创作空间（`ui/studio.js` 的隔离测试已兼容 `$` 桩）。

## 已知限制

- 不是 Remy/官方 3DGS 商业级：物体模式无 COLMAP；场景模式用 COLMAP 稀疏 SfM 但无稠密 MVS；训练器是自研
  PyTorch rasterizer（无 CUDA 扩展、无球谐，仅 DC 颜色），不是 gsplat/官方 gaussian-splatting；无 360° 全表面保证。
- 物体模式依赖短基线视差；场景模式依赖连续慢速重叠镜头。固定机位、纯旋转、切镜、剧烈变焦、动态主体都会降低质量；
  未拍到区域无法恢复。场景模式非米制尺度（由 COLMAP 归一化）。
- 输出场景为近似高斯（各向异性对角协方差），PLY 为标准 3DGS 属性布局，但仅供本机/兼容查看器使用；
  不等同于官方 3DGS 训练结果。
- 文件导出单文件上限 160MB（物体 900k / 场景 1.2M 高斯上限内）。
- 预览补缝只影响 WebGL 预览；导出数据不带补缝层。
- 本机没有实体环绕采集设备/转台；测试素材为手持实拍。

## 文件

| 文件 | 作用 |
|---|---|
| `backend/gs_reconstruct.py` | 抽帧、位姿、训练、评估、导出 |
| `backend/gs_scene.py` | 场景模式：ffmpeg 抽帧、COLMAP CPU SfM、模型解析/归一化、调用训练器 |
| `backend/gs_depth.py` | 多视角深度、锚点补点、位姿精化 |
| `docs/SCENE-3DGS-RESEARCH.md` | Remy 与 OOOSplat/Brush/纯 PyTorch/gsplat 调研与选型 |
| `backend/gs_jobs.py` | 单任务队列、上传、取消、历史、产物读取 |
| `backend/studio.py` | `/api/gaussian/*` 路由与 token |
| `ui/perform/gaussian.html` / `gaussian.js` | 页面、对照、导出 |
| `ui/perform/splat.js` | WebGL2 高斯预览 + 补缝层 |
| `ui/studio.html` / `studio.js` | 侧栏入口、iframe、自动启动保护 |
| `tests/test_gaussian_studio.py` | 路由/安全/预览/参考图测试 |
| `backend/gs_tools.py` | Agent/对话：gaussian_rebuild / gaussian_list |
| `tests/test_gs_agent.py` | 工具注册、确定性路由、列表/开始校验 |
| `tests/test_gaussian_gallery.py` | 作品库高斯卡片/深链 |
| `tests/test_gs_scene.py` | COLMAP 解析/场景校验/模式接线 |

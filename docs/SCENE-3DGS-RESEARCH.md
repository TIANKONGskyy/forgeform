# 场景级 3DGS 方案调研与选型（2026-12-17）

用户要求：**“场景的 3DGS 建模能力也加上，你 Remy 的方案等开源方案你都看看”**。
结论先写：**Remy 是 KIRI 的闭源手机 App，不能本地集成；开源方案里 OOOSplat/Brush 需要 Vulkan（这台 V100 是 TCC，跑不了），纯 PyTorch 视频 3DGS 太慢；最终落地为 COLMAP 4.2.1 CPU + ForgeForm 自研快速 splat 训练器**，新增「场景」模式。

## 1. Remy 怎么做（KIRI，闭源）

来源：[HarmonyOS SDK 携手 Remy](https://tech.ynet.com/2025/12/23/3971179t3264.html)、[36Kr 报道](https://www.c114.net.cn/industry/120478.html)。

- 采集：手机 AR Engine 提供相机图像 + **逐帧位姿**；用轨迹球实时显示覆盖范围，引导补拍未覆盖区域。
- 云端：位姿帮助图像配准，降低 3DGS 重建成本；AR 位姿同时给模型/场景**尺度**，可生成运镜视频。
- 端侧：拍完立即输出**稠密点云**先预览，云端 3DGS 完成后替换；3D 内容以 Interactive Photo 形式 360° 查看。
- 性质：闭源商业 App + 云服务，无法嵌入 ForgeForm；可借鉴的是「引导采集 → 位姿 → 快速点云预览 → 3DGS 精修」四段式。

## 2. 开源方案逐项看

| 方案 | 做法 | 在本机（Windows + Tesla V100 32G，TCC）实测 | 结论 |
|---|---|---|---|
| **OOOSplat** | Tauri 本地 App，FFmpeg/COLMAP/**Brush** 一键场景 3DGS；视频/图片/全景，质量档，Agent/MCP | 下到 OOOBrush 1.3.0 + ooosplat-colmap 4.2.1；Brush 启动连 Vulkan 失败（`enumerate_adapters failed`），回退 `Microsoft Basic Render Driver` 后 shader 缺 `SUBGROUP` 能力 | 引擎可用但本机 TCC 无 Vulkan，**不能训练**；COLMAP 部分可用 |
| **Brush** | Rust + Burn/WGSL，跨平台/浏览器，支持大场景 | 同上；V100 是 TCC，无图形/Vulkan | 本机不可用；换成 WDDM 或普通显卡可再评估 |
| **3D-Gaussian-Splatting-Reconstruction** | 纯 PyTorch 光栅化（免 CUDA 编译），内置 OpenCV/COLMAP 位姿、回环/PGO、密度控制，宣称 100–200 帧场景 | 能用（`.venv` torch 2.14+cu126, CUDA 可用）；30 帧/120 epoch 跑 10 分钟仍未完（120 个 epoch × 30 帧） | 思路完整、可作为参考；纯 PyTorch 光栅化对 60–100 帧场景**太慢** |
| **gsplat / 官方 3DGS** | CUDA 光栅化；gsplat 是 nerfstudio 生态的标准快速实现；官方 3DGS 为经典场景基线 | 官方仅 Linux 预编译 wheel；Windows 需自编 CUDA 扩展（torch 2.14/cu126 + VS） | 质量/速度上限最高，但本次未自编；后续可把训练器替换为 gsplat |
| **COLMAP 4.2.1** | 特征/匹配/增量式 SfM；COLMAP 4 的 CUDA 路径要求 CC≥7.5，V100 是 7.0 | CPU 路径实测：40 帧约 2.6 min；60 帧约 7.6 min；60/60 帧注册，14,032 点，平均重投影误差 0.72 px | **可用**，作为场景位姿来源 |

参考链接：[OOOSplat README](https://github.com/ooolabdev/ooosplat)、[Brush README](https://github.com/ooolabdev/OOOBrush)、[3D-Gaussian-Splatting-Reconstruction](https://github.com/Chi-Blaze-B/3D-Gaussian-Splatting-Reconstruction)、[gsplat](https://github.com/nerfstudio-project/gsplat)、[OOOSplat COLMAP runtime](https://github.com/ooolabdev/ooosplat-colmap/releases/tag/colmap-4.2.1-runtime.3)。

## 3. 选型：COLMAP CPU + ForgeForm 快速训练器

- 本机 `.venv` 有 CUDA 版 PyTorch；ForgeForm 现有 splat 训练器已能在 V100 上 44 s 完成 60 帧/386k 高斯两阶段训练（见下），**不需要 CUDA 扩展编译/Vulkan**。
- 场景模式复用该训练器：`train(..., precomputed=(K,P,frames,X,None,ref,error), scene=True)`；COLMAP 给位姿/稀疏点，渲染器做多视角深度种子 + 两阶段优化。
- 与 Remy 的差异：手机 AR 位姿/尺度换成 **COLMAP 离线位姿**；场景归一化到参考相机深度≈1（非米制）；没有端侧稠密点云预览（用 COLMAP 稀疏点/最终 Gaussian 预览）；不依赖云。

## 4. 本机实测

| 测试 | 输入 | COLMAP | 训练 | 结果 |
|---|---|---|---|---|
| 场景 40 帧 fast | `VID_20260803_223735.mp4` 16s 起 12s（桌面/花/背景房间，竖屏 4K） | 40/40 注册，13,613 点，0.71 px；约 2.6 min | 约 20 s | 148,964 高斯，留出 PSNR 20.15 dB，±40° 未覆盖 60%/77%（12s 弧段短） |
| 场景 60 帧 fine | 同上 16s 起 24s | 60/60 注册，14,032 点，0.72 px；约 7.6 min | 44.1 s（386,144 高斯，25.0MB PLY） | 留出 PSNR 21.37 dB，±40° 未覆盖 2.51%/2.93% |
| 物体模式 5.17.0 | 4–5s 片段/GLB 环绕 | 无 | 25–58 s | 20–29 dB（对照） |

场景 60 帧 preview：`outputs/audit/2026-12-17/scene-table-60-preview.jpg`（桌面、花、背景均有还原；仍偏软/有浮点，属于场景模式第一版，不是 Remy 商业级）。

## 5. 场景模式边界

- 输入 8–60 秒；40/60/80 帧（fast/fine/pro）；COLMAP CPU 约 3/8/15 分钟，训练 20s–2min；总耗时约 4–15 分钟。
- 需要连续、慢速、有重叠的镜头；动态人物/快速转身会失败或重影；纯色/反光/严重运动模糊会定位失败。
- 尺度和位姿来自 COLMAP，非米制；没有 AR 轨迹球实时引导；建议拍两圈，第一圈慢速环视、第二圈补死角。
- 首次使用自动下载 COLMAP runtime（约 106MB，缓存到 `runtime/engines/colmap`）；也可 `FF_COLMAP` 指定已有 `colmap.exe`。
- 纯 PyTorch 训练器对 80 帧 pro 会显著变慢；要更快/更高质量，下一步可把训练器换成 gsplat（CUDA）或用支持 Vulkan 的显卡跑 Brush/OOOSplat。

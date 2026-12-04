# 能力矩阵与版本号规则（2026-12-04）

> 版本号是**代码**的版本，不是"能力全开"的承诺。同一份代码在不同机器上能跑哪些能力，
> 取决于显存、权重、ComfyUI、磁盘 —— 所以每次发版都附一张本机矩阵，别用版本号推断能力。

## 一、版本号怎么定（规则）

| 变更 | 位 | 例 |
|---|---|---|
| 能力被移除 / 行为破坏性变化 | 主版本 X | 4.0.0 |
| 新增或**恢复**一项用户可见能力 | 次版本 Y | 3.46.2 → 3.47.0 |
| 只修缺陷，能力集合不变 | 修订 Z | 3.46.1 → 3.46.2 |

判定依据是**能力集合的变化**，不是代码行数：修一个 404 不改能力集合 → 走修订；
把"从零装齐"或"双端循环"这类新入口交付出去 → 走次版本。

## 二、能力清单（产品入口 + 依赖 + 本机实测）

本机 = Gooxi / Tesla V100 32G（2026-12-04 实测，`tools/doctor.py` 10/11、
`tools/capability_doctor.py` 1/5 完全就绪 —— 差的是 ComfyUI 没启动与一个精修权重）。

| 能力 | 产品入口 | 硬依赖 | 本机（V100） | 判定 |
|---|---|---|---|---|
| 对话解析需求 | 界面聊天 / `agent.plan` | LLM（Ollama 或远程） | provider=remote 未配 → 本地 Ollama 未起，走关键词兜底 | 代码就绪，**环境缺对话模型** |
| 文生图 | 「🎨 生成图片」 | ComfyUI 或 diffusers 直连 | ComfyUI 8188 未启动 | 代码就绪，**环境缺服务** |
| 参考图改图 | 上传参考图 | Qwen-Image-2.1（ComfyUI） | 同上 | 同上 |
| 单图建模 | 「🧊 生成建模」 | Hunyuan3D（ComfyUI 或 hy3dgen） | 3D 权重 2/3 就位 | 就绪（未跑推理验收） |
| 多视图建模 | `generate_3d_multiview` | Hunyuan3D 2mv | ComfyUI 离线 | 代码就绪，环境缺服务 |
| 贴图 PBR | 能力台 `cap_paint` | Paint PBR 权重 + ComfyUI | ComfyUI 离线 | 代码就绪，环境缺服务 |
| 骨骼绑定 | 能力台 `cap_rig` | 无（模板档纯 CPU） | ✓ 实测 53 s / 14 关节 | **就绪** |
| 语义骨骼 | `cap_rig` RigAnything | RigAnything 2.2 GB | 未装 | 可选增强 |
| 动画 | `cap_motion` | Blender + 已蒙皮 GLB | ◐ 仅人形模板可用 | 受限 |
| 精修 | `cap_refine` | Direct3D-V3 + shape_transformers_512（4.6 GB） | ✗ 缺权重 | 环境缺权重 |
| 导出 STL | 「导出 STL」 | 无 | ✓（水密兜底 pymeshfix） | **就绪** |
| 一键装齐 | `python tools/auto_setup.py` / `装齐.bat` | 网络 | ✓（本机模拟 6 GB 机器选到 starter，17.3 GB） | **就绪** |
| 双端循环 | `tools/relay.py` + zykt.space | 网络 + 令牌 | ✓（上报/发版/取包实测） | **就绪** |
| 诊断摘要上传 | Studio「上传诊断」 | 站点 `/v1/diagnostics` + 本机接收器 | ✓（201 + 落盘） | **就绪** |
| PyTorch 安装 | 安装器 pydeps 步骤 | 阿里云 wheel 镜像 | ✓（torch 2.14.1+cu126，2.48 GB） | **就绪** |

笔记本（RTX 3060 Laptop 6 GB / 16 GB）2026-12-04 实测：`tools/doctor.py` 10/11
（Torch CUDA ✓、3.11.9、依赖齐全），**装齐完成** —— `backend.mode=direct`、
`stages.image=sd15`、`stages.3d=hunyuan_mini`、`runtime.low_memory=true`。
实跑：对话 0.21–0.58 s 非空（3/3）、出图 sd15 512²（快速 6.0/12 步 8.6 s、标准 7.5/25 步 10.9 s）、
建模 hy3dgen 2mini 端到端出一条 3D。

**一条实测修正**（3.47.5）：sd15 之前的"背景平行条纹 + 齿形崩坏"**主因是 PNDM scheduler**，
不是高 CFG —— 同样 CFG 7.5 换成 DPM-Solver++ 后条纹消失、齿形可数，耗时还略降。
另外它的合法出图拉普拉斯方差 0.0161–0.0227，旧噪声闸 0.015 会误判成"量化坏了"，
现在 SD 族阈值是 0.08。

**四档完整实测**（2026-12-04，sd15 + DPM-Solver++，同 seed）：

| 档位 | CFG | 步数 | 耗时 | sharpness |
|---|---|---|---|---|
| 快速 | 6.0 | 12 | 10.0 s | — |
| 标准 | 7.5 | 25 | 10.9 s | 0.0034 |
| 高质量 | 8.0 | 37 | 13.3 s | 0.0019 |
| 极致 | 8.5 | 50 | 16.5 s | 0.0032 |

**3D 端到端**（hy3dgen 2mini，直连，672 面/秒级差异很大）：

| 输入 | 耗时 | 面数 | 水密 | 连通块 |
|---|---|---|---|---|
| 机械齿轮图（标准档出图） | 36.8 s | 210,952 | **True** | 7 |
| 鸭子图（快速档出图） | 552.7 s | 164,832 | False | 6 |

同一台机器两次差 15 倍，说明 3D 耗时主要由**输入图的细节/背景**决定，不是固定开销。



## 三、3.46.2 → 3.47.0 的依据

自 3.43.0 以来新增/恢复了四项用户可见能力：

1. **一键装齐**（`tools/auto_setup.py`、`装齐.bat`、`一键开始.ps1` 接线）
2. **双端循环**（`tools/relay.py` + 站点 `/api/relay` + `/api/relay/blob`）
3. **诊断摘要上传**（Studio 按钮 → 站点 `/v1/diagnostics` → 本机 18761 接收器）
4. **PyTorch 国内镜像安装**（阿里云 pytorch-wheels，恢复"6 GB 笔记本能装上"这条路）

按规则属于次版本变更。3.43.1–3.46.2 当时是按"修缺陷"发的，这一版把版本号补正到与能力集合一致；
本版**不改功能**，只补矩阵与文档。

## 四、每台机器怎么取自己的矩阵

```powershell
python tools\doctor.py            # 11 项环境（秒级）
python tools\capability_doctor.py # 5 项能力（秒级，四类"就绪/缺依赖"判定）
python tools\verify_capabilities.py rig     # 真跑一项（约 1–2 分钟/项，其余同理）
```

`python tools\relay.py report` 会把 `doctor.txt` 一起打包上来，服务端据此更新矩阵。

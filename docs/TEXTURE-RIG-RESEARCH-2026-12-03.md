# 贴图与自动绑骨：配置研究（2026-12-03）

目标设备：Windows、NVIDIA 独显约 6 GB、系统内存 16 GB。本文区分已经验证的实现、历史测试和建议研究路线；不把高配置机器结果等同于目标笔记本实测。

## 结论

1. 现有 Hunyuan3D Paint PBR 链路不适合作为 6 GB 显存设备的默认方案：项目历史 V100 测试中快速档峰值约 9.7 GB、完整档约 10.7 GB；Tencent 原版官方给出的贴图需求是 21 GB。不同实现和配置的数字不能混为一谈。
2. 第一优先级建议采用 CPU Blender 模板绑骨。它无需下载 AI 骨架权重，适合先打通人形、四足和机械结构的基础流程；模板不保证任何网格都能正确变形。
3. RigAnything 可作为非商业研究的实验档。其上游 Adobe Research License 限定非商业研究用途；商用铸想不能直接将该路线当作可商用功能。项目历史测试约 4.7 GiB，但另一处记录的设备峰值为 5,669 MiB；加上 Windows 桌面和其他进程，6 GB 设备余量很紧。显存与内存峰值、模型质量、Windows 安装都必须在目标设备验证。
4. 6 GB 的贴图优先研究“低资源图片生成/参考图 → Blender 投影、UV 烘焙与缝隙修补”的分阶段路线。该路线目前只是设计建议，不是铸想现有的开箱能力，不保证完整 PBR 或多视角一致性。

## 当前源码与验证

### CPU 模板绑骨

- 产品入口：`backend/capability_ui.py` 的 `do_rig` → `backend/rigging.py` → `tools/asset_refine_rig.py` → `tools/backends/rig/auto_rig.py`。
- 依赖 Blender 可执行文件，当前项目使用 Blender 4.2；不需要 RigAnything 权重，执行器使用 CPU。网格可用 STL、OBJ、GLB，输出独立 GLB。
- `backend/rigging.py` 通过 GLB 检查 skins、关节、JOINTS_0、WEIGHTS_0；这只能证明文件含骨架与权重，不证明骨骼语义正确、网格变形质量合格。
- 2026-12-03 本机验证：Blender 已安装；使用临时简单人形几何体调用 `bind_model(tier="template", template="humanoid")`，20.7 秒生成 GLB，校验结果 1 个 skin、21 个关节。本机内存和显存高于目标设备，未验证复杂角色、后续动作或实体笔记本。
- 当前能力自检只判断脚本和 Blender 文件存在，不能证明任意输入都能绑骨成功。
- 失败路径存在一个待修问题：`tools/asset_refine_rig.py` 的 `rig()` 在模板未产出文件时引用未定义的 `use_riganything`，可能掩盖原本的绑定错误。`auto` 的描述和实际分支也不一致；须先修正并验证失败提示与降级行为。

### RigAnything

- 代码已有独立调用路径：`backend/rigging.py` → `tools/asset_refine_rig.py` → `tools/backends/rig/run_riganything.py`。AI 档会检查空闲显存、GPU 温度并校验 GLB 蒙皮。
- 官方说明推荐隔离 Python 3.11 环境、匹配 CUDA 的 PyTorch、项目 requirements、bpy/Blender 和模型 checkpoint。官方示例将网格简化到 8192 面；铸想现有脚本在超过 20,000 面时尝试简化到 8192 面，依赖 pymeshlab。
- 上游源码许可证为 [Adobe Research License](https://github.com/Isabella98Liu/RigAnything/blob/main/LICENSE.md)，限定非商业研究用途；代码和权重的具体分发及商用条件应分别核实。正式商用方案应另找适用的实现或取得必要授权。
- 当前打包路径尚不闭环：下载清单把权重放在 `work/research/rig/models/riganything_ckpt.pt`；仓库执行器却从自身的 `tools/backends/rig/models/` 和 `tools/backends/rig/third_party/RigAnything` 读取文件，并期待同目录 `config.yaml`。另需独立 Python 环境。干净安装不能只看权重下载成功就宣称就绪。
- 现有 `4500 MiB` 空闲显存门槛低于项目另一条记录的 5,669 MiB 设备峰值；必须按模型、网格和真实硬件实测设定保守门槛，不能将 4.7 GiB 直接当作稳定保证。
- 角色骨骼数不固定；需检查骨架拓扑、权重和至少一种动作姿势的拉伸/穿插，不能只断言关节数。

### Hunyuan3D Paint PBR

- 产品入口：能力工作台 `do_paint` → `tools/paint_asset.py`。输入为网格与参考图，输出带纹理 GLB。
- 需要对应 ComfyUI、`ComfyUI-Hunyuan3D-Paint`、`LocalResearchLoadMesh` 节点、完整 diffusers 权重目录、适配的 PyTorch/CUDA 原生光栅化扩展。`vocab.json` 与 `merges.txt` 要一致。
- 当前工作流代码的预检依赖 `FORGEFORM_COMFYUI`，而能力自检使用 `FORGEFORM_COMFY_DIR`；旧默认路径均指向开发机。应统一为应用实际配置并逐项验证，不能依赖固定 D 盘路径。
- `tools/bootstrap_models.py` 的 paint 清单只列两个权重文件并写入不同目录；现有 `paint_asset.py` 需要完整 diffusers 目录，二者不能视为可直接一键配置完成。
- 项目 2026-11-27 V100 测试：快速档 4 视角/8 步/1024² 约 458 秒、9.7 GB，且贴图有噪声；完整档 6 视角/12 步/1024² 约 1236 秒、10.7 GB。另一轮测试曾遇到 `custom_rasterizer_kernel` 与 torch 2.7 不兼容，需对具体版本重新验证。
- 本机 2026-12-03 `capability_doctor`：贴图缺对应节点和权重。没有运行 PBR 推理，因此不宣称当前机器就绪。

## 6 GB 贴图研究路线（待开发）

1. 输入网格和参考图，保留原件；检测拓扑、现有 UV、尺寸与材质；用受限的简化副本做计算。
2. 为无 UV 网格生成 UV，使用低分辨率图集作为首轮目标（建议从 512 或 1024 开始验证）。这只是实验参数，不是资源保证。
3. 将参考图投影到可见表面，按需生成少量补充视角；优先复用已安装的轻量出图模型。逐视角执行并释放自身不再使用的模型，避免与建模/对话模型同时占用显存。
4. CPU 进行 UV 烘焙、边界扩展和缺失区域标记；允许局部编辑和人工复核。单张正面参考图无法可靠推断背面与隐藏区域。
5. 输出包含图像和 UV 的 GLB；检查材质引用、UV、纹理尺寸、视角接缝和缺失区域。先称为颜色贴图，不应声称自动生成了真实的金属度、粗糙度或法线贴图。
6. 再研究 PBR：以有来源的材质参数或专门模型生成各通道，检查一致性。CPU offload 可能节省显存但会增加系统内存和耗时，具体实现不一定支持；需分别验证。

## 建议开发与验收顺序

1. 修复模板绑骨失败分支；消除硬编码路径；在安装向导中探测 Blender 并提供可选配置，明确不改用户原模型。
2. 让 RigAnything 源码、固定版本依赖、checkpoint/config、目录解析及环境检查使用同一安装清单；每项缺失都明确显示。无需在默认基础安装时强制下载。
3. 增加 6 GB 配置的资源预检和明确状态：已验证、实验、资源不足、依赖未就绪；显存探测失败时不能把 AI 档默认判为安全。
4. 完成低资源颜色贴图原型；提供可恢复进度、资源释放与真实产物校验；现有 PBR 档仅在资源与依赖满足时推荐。
5. Windows 16 GB/6 GB 实机覆盖干净安装、断网重试、软硬件检测、模板和 AI 绑定、复杂网格、贴图、GLB 重新打开、纹理/权重检查及简短动作预览；记录全机内存、显存峰值、耗时、文件大小、成功率和失败日志。

## 参考资料

- [Tencent Hunyuan3D 2.1 官方仓库及资源要求](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1)
- [RigAnything 官方项目与环境说明](https://github.com/Isabella98Liu/RigAnything)
- [RigAnything 官方模型卡](https://huggingface.co/Isabellaliu/RigAnything)
- [RigAnything 源码许可证](https://github.com/Isabella98Liu/RigAnything/blob/main/LICENSE.md)、[Hunyuan3D 2.1 许可证](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1/blob/main/LICENSE)
- [Blender 4.2 LTS](https://www.blender.org/download/lts/4-2/)
- [Diffusers 内存优化及 CPU offload 说明](https://huggingface.co/docs/diffusers/optimization/memory)
- [项目历史测试矩阵](TEST-MATRIX-2026-11-27.md)、[后续环境验证](VERIFICATION-SUMMARY-2026-11-28.md)、[6 GB 笔记本方案](WINDOWS-NVIDIA-6GB.md)

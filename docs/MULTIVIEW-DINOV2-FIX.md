# 多视图建模：DINOv2 参数名兼容修复（2026-12-07）

## 现象

多视图建模必然失败，报：

```
RuntimeError: Error(s) in loading state_dict for SingleImageEncoder:
    Missing key(s): main_image_encoder.model.encoder.layer.0.attention.q_proj.weight ...
    Unexpected key(s): main_image_encoder.model.encoder.layer.0.attention.attention.query.weight ...
```

权重文件本身是完整、哈希正确的（`sha256 dcd6e271...`，4,930,777,530 字节），
图也被接受，**只在这个节点加载时崩**：
`[Comfy3D] Load Hunyuan3D V2 ShapeGen Pipeline`。

## 根因

transformers 4.x → 5.x 改了 Dinov2 的参数命名：

| 4.x（2mv 权重的命名） | 5.x（当前 transformers） |
|---|---|
| `attention.attention.query` | `attention.q_proj` |
| `attention.attention.key` | `attention.k_proj` |
| `attention.attention.value` | `attention.v_proj` |
| `attention.output.dense` | `attention.o_proj` |
| `mlp.weights_in` (8192,1536) | `mlp.gate_proj` (4096,1024) + `mlp.up_proj` (4096,1024) |
| `mlp.weights_out` (1536,4096) | `mlp.down_proj` (1024,4096) |

Hunyuan3D-2mv 的权重按 4.x 名训练。**危险点**：这个失败不会让模型停下来，
conditioner 整组被丢弃后静默保持随机初始化 —— 模型照跑，出一个几何完全不对的网格。
上游 sglang 记录过同一个坑（PR #42784），结论一致：必须在 `load_state_dict`
前做名字映射。

## 修法

改 `ComfyUI-3D-Pack-main/Gen_3D_Modules/Hunyuan3D_V2/hy3dgen/shapegen/models/conditioner.py`
的 `ImageEncoder`：

1. 加映射表 `_DINOV2_LEGACY_TO_NEW` 与 `_map_legacy_dinov2_keys()`；
2. 在 `__init__` 里给 `self.model` 挂 `_register_load_state_dict_pre_hook`，
   在加载前**原地**改名（必须删旧键再加新键，只 `update` 新增键不会被消费）；
3. 判断是否改名用「键集合有没有变」，**不能**用条目数 —— `mlp.weights_in`
   会拆成两条，数目反而变多，用长度判断会把整次映射当成失败跳过。

不动 transformers 版本：ComfyUI 环境是 5.24.1，降到 5.14.1 会连带 `tokenizers`
版本约束冲突（需要 `tokenizers<=0.23.0`，上游只有 `0.23.0rc0`），代价远大于收益。

## 实测

本机 V100 32G，四张同一张图作为 front/back/left/right：

```
[hy3d] DINOv2 旧参数名 → 新名映射 480 项（transformers 5.x）
LOADED OK
elapsed 121.5s
success: True  path: outputs/3d/model_mv_1796644472.glb
REAL MESH: 40000 faces, watertight=True, 703KB
```

同机复测文生图（z_image，512²）仍正常，改动没有波及出图链路。

## 注意：这个补丁不在本仓库里

补丁改的是 **ComfyUI 的 custom_nodes 目录**，不属于 ForgeForm 代码树。
重装 ComfyUI、或升级 ComfyUI-3D-Pack 会覆盖掉它。升级插件后如果多视图
又开始报上面的 `Missing key(s) ... q_proj`，按本文档重新打一次即可。

顺带记录同目录下另外两处为了本机能跑而做的兼容（2026-12-07）：

- `nodes.py`：部分算法（StableFast3D / TripoSG / Era3D / PartCrafter / Stable3DGen）
  缺依赖时降级成占位类，不再拖垮整个插件（原先一个缺 `slangtorch` 就让 97 个
  `[Comfy3D]` 节点全部消失）。
- `shared_utils/image_utils.py`：`torch_imgs_to_pils` 按实际通道数选 mode，
  原先 4 通道数据硬套 `mode="RGB"` 会让像素错位。

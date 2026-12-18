# 铸想创作套件 · P0-A 可编辑资产（v5.22.0）

> 目标：把铸想从「一次性生成器」变成「可迭代、可回退的资产工作台」。
> **2026-12-18 晚（v5.22.1）**：按用户要求，默认 UI 已恢复为 5.21.3 的「创作空间」（7860）；本套件不再自动启动、
> 不再替换 `/suite` 入口，**能力/数据/接口全部保留为可选工具**：需要时手动运行
> `.venv\Scripts\python.exe tools\suite_server.py`（`http://127.0.0.1:7870/`）。旧界面与旧能力不受影响。
> 数据：`outputs/suite/<作品ID>/suite/`；旧 `projects/*`、`outputs/gallery-*` 只读导入，不改原文件。

## 能做什么

- **作品导入**：从旧项目（`projects/*`）或 gallery 作品（`outputs/gallery-*`）导入为可编辑资产；自动带参考图。
- **直接编辑（不重跑生成模型）**：
  - 尺寸：按高度 mm 等比缩放（也可指定宽/深/比例）
  - 切底：自动探测底座（探测失败兜底 6mm）或切掉底部 N mm，切面封口
  - 减面：到目标面数或比例（二次误差简化）
  - 颜色/材质：平涂 PBR（颜色、金属度、粗糙度）
  - 贴图：参考图正面投影 + UV 烘焙（纯 CPU；也可上传图片）
  - 改名
- **自然语言修改**：例如「把高度改成 60 毫米，然后减面到 2 万」「改成红色，哑光」「切掉底座」「用参考图贴图」「改名为夜灯」；同一句可拆多 op，逐个生成版本；相邻材质合并为一个版本。
- **版本**：每次编辑追加一个版本（v001、v002…），**旧版本与文件永不覆盖**；可预览任意版本、对比指标、回退（回退只改 active，不删后续版本，可再切回）。
- **下载**：当前/任意版本 GLB（Y-up、含 PBR/贴图）与 STL（mm、Z-up、水密优先）。
- **Agent 同一套 API**：UI 按钮与对话都落到 `POST /api/projects/{id}/op` 或 `/agent`；每个版本记录 author=human/agent、op、参数、指标。

## 实测（2026-12-18，本机 V100 空闲/纯 CPU）

demo 作品 `20261218-174316-owl`（夜灯猫头鹰，84,996 面 GLB/80,000 面 STL，水密）：

| 版本 | 操作 | 结果 |
|---|---|---|
| v001 | 导入 | 80,000 面，56.7×58.8×80.0mm，水密 |
| v002 | 「把高度改成 60 毫米」 | 42.5×44.1×60.0mm |
| v003 | 「自动切底」 | 兜底切 6mm → 70,710 面，54.0mm，水密 |
| v004 | 「改成朱砂红，哑光」 | #d93a2f，粗糙 0.86，金属 0 |
| v005 | 「减面到 3 万」 | 30,000 面，水密 |
| v006 | 「用参考图贴图」 | 30,000 面，UV 贴图 GLB，PBR 白色基底 |

另 `20261218-174325-robot`（机械摆件）v003：高 70mm、古铜金金属。GLB 已验证 Y-up（高度在 Y）、PBR 因子/贴图写入正确；STL 为 mm/Z-up。全链路无 GPU 依赖（仅 CPU；xatlas 贴图烘焙约数秒）。

## 启动

```powershell
cd D:\ForgeForm-oss
.venv\Scripts\python.exe tools\suite_server.py --port 7870
# 浏览器 http://127.0.0.1:7870/
```

- **v5.22.1 起已撤销自动启动与 `/suite` 跳转**：默认只开「创作空间」；套件按上面的命令手动启动。

## 接口（详见 `outputs/audit/2026-12-18/vision/P0A-UI-CONTRACT.md`）

```
GET  /api/health | /api/ops | /api/sources | /api/projects | /api/projects/{id}
POST /api/import {source_id,title}
POST /api/projects/{id}/op {op,params}
POST /api/projects/{id}/agent {text,image_base64?,filename?}
POST /api/projects/{id}/restore {version}
GET  /api/projects/{id}/file/{version}/model.glb|model.stl
GET  /api/projects/{id}/ref/{name}
GET  /api/sources/preview?source_id=...
```

## 设计/数据模型

- `outputs/suite/<id>/suite/project.json`：`{schema,id,title,active_version,versions[],refs[],source,events[]}`。
- 每版本：`versions/vNNN/{model.stl, model.glb, meta.json}`；`meta.json` 含 material/texture/metrics。
- 版本记录：`{id,parent,created,author,op,params,note,metrics,files}`；append-only。
- 参考图：导入时复制到 `suite/refs/`；上传贴图存 `suite/uploads/`（≤16MB，PIL 校验）。
- 单位：STL mm/Z-up；GLB 导出时转 Y-up；`metrics.extents_mm=[宽,深,高]`（原始 Z-up 顺序）。
- 可编辑资产模型（P0-A 实现）：Project → AssetVersion → Op 栈；后续 P1 在此之上加场景/图层/时间线。

## 已知边界（P0-A 不做/待做）

- 不做生成式局部重绘（inpaint 权重缺失）；P0-B 补 2D 选区/表情包。
- 贴图为正面投影（单视角），背面为估算；不做多视角/PBR 烘焙。
- 改颜色/材质会清掉贴图（恢复平涂）；贴图后改色即替换。
- 旧 GLB 材质/贴图不迁移进规范 STL（只读初始色；贴图用参考图重做）；保留旧 GLB 原文件不动。
- 不做多用户/权限/协作；仅 `127.0.0.1` 本机服务。
- 版本对比为指标对比 + 预览切换；P1 做并排对比/差异图。
- 自动切底对融合式底座（owl/robot/cat 这些样本）探测不到，按 6mm 兜底并标注 fallback；可手动指定 mm。

## 测试

```powershell
cd D:\ForgeForm-oss
$env:PYTHONPATH=''; $env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe -m pytest tests\test_suite_p0a.py -o addopts="" -q
```

覆盖：单位/解析、切底/减面/材质/贴图/改名、版本/回退、上传贴图、HTTP 流程、越界拒绝、GLB Y-up/PBR。

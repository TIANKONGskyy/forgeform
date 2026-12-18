# 拆件 / 连接件 / 打印检查 / 3MF（P0-2）

> 2026-12-18，v5.24.0。入口：旧「创作空间」→「更多工具」→「🛠 能力工作台」→ **⑥ 拆件 / 打印 3MF**；
> 命令行 `python tools/part_split.py --mesh model.stl --parts 2`。纯 CPU（trimesh/manifold3d），无 GPU/云。
> 参考：Meshy Auto Split（连接件/3MF/打印向）、Tripo 3D Print Check & Repair、Bambu/Prusa 分件装配工作流。

## 能做什么

1. **自动拆件**：沿 Z/X/Y 选切面，拆 2 或 3 件；候选切面按「最小件体积占比 + 水密 + 碎片惩罚」择优；每件取最大连通体，丢弃碎片记入报告；切面封口。
2. **双销连接件**：相邻件之间自动加「销 + 销孔」（防转）；销径按截面自适应（默认 10% 短边，2.2–5mm），单边间隙默认 0.4mm、销高 8mm；截面太窄自动退化为单销并在报告标注。
3. **打印检查**：输入/各件水密、单连通、尺寸 ≤ 打印机上限（默认 220mm）、壁厚抽样（面心向内射线，阈值 1mm，仅提示）、连接件是否生成、防转（≥2 销/处）、装配导出、碎片清理；给出 `printable` 闸门。
4. **导出**：
   - 逐件 `part_01.stl`…（mm、Z-up、**已居中落床**，可直接拖进切片器）；
   - `assembly.3mf`（多 object、装配坐标、mm、Z-up；最小 OPC/core 3dmodel；可在 Bambu Studio/PrusaSlicer 打开为多对象）；
   - `assembly.glb`（Y-up 预览；旧创作空间 Model3D 直接显示装配体）；
   - `split_report.json`、`README.txt`（零件/连接件/打印建议/装配顺序/检查）；
   - `split_<名>_<时间>.zip`（全部打包下载）。
5. **CLI**：`tools/part_split.py`（同代码；`--print-only` 只检查；`--json` 全量输出）。

## 实测（2026-12-18，本机 CPU）

| 样本 | 结果 |
|---|---|
| `gallery-1216/robot`（79,922 面 / 46.9×25.2×80mm） | 2 件，切面 52.0mm，4.2s；parts 55,820/25,910 面，均水密/单连通；**1 销**（截面窄→单销；防转 WARN）；壁厚抽样 min 0.42mm（WARN，尖角）；检查 8/10 PASS，闸门 PASS；ZIP 3.4MB |
| `gallery-1216/owl`（80,000 面 / 56.7×58.8×80mm） | 2 件，切面 36.0mm，5.0s；39,160/44,372 面，均水密；**2 销防转**（r=5mm，间隙 0.4）；壁厚 warn；闸门 PASS；ZIP 3.6MB |
| 三件/多方向/无销/坏网格 | 单测覆盖（box 3 件 4 销、x 轴、no-pins、开放网格检查） |

- 3MF 结构已用 XML 解析验证（2/3 object + build item + 顶点/三角）；GLB 可被 trimesh 读回 2 几何。
- 旧 UI 真浏览器 E2E（Edge/CDP）：打开「更多工具→能力工作台→⑥ 拆件」，上传 robot.stl → 拆件 4.26s → 装配 Model3D 显示、ZIP 3.3MB 可下载、报告日志显示；截图 `p0a-shots/80-split-print-ui.png`。

## 设计/实现

- `backend/part_split.py`：`split_mesh()` / `print_check()` / `thickness_probe()` / `write_3mf()`；`_slice_halves`（earcut cap）、候选切面评分、`_add_pins`（双销+销孔，manifold 布尔）、`_bed_centered`（STL）、`_y_up`（GLB）。
- `backend/capability_ui.py`：能力工作台新增 tab「⑥ 拆件 / 打印 3MF」（原「⑥ 我的资产」顺延为 ⑦）；旧 UI 布局/其它 tab 不动。
- `tools/part_split.py`：CLI。
- `tests/test_part_split.py`：5 条（双销/三件/x轴无销/坏网格/非法参数）。
- 说明：本版按「连接件=双销」实现；榫卯/卡扣/螺丝柱模板、切面避薄壁/避悬空、多打印机尺寸预设、3MF 逐件变换暂未做（P1）。

## 边界（如实）

- 壁厚抽样是**射线提示**，不是严格最小壁厚；尖角/薄耳会报 0.4–0.5mm（如 robot 尖角），请按切片预览确认。
- 自动切面只按「体积均衡 + 水密 + 碎片」择优，未做应力/外观/支撑评估；需要时可换方向或手动切面（`fractions` API 支持，UI 暂未放开）。
- 窄截面自动单销（robot）→ 防转 WARN；可换方向或减小销径/切面重试（UI 暂未提供销径输入，CLI 有 `--pin-diameter`）。
- 3MF 为装配坐标多对象（无逐件变换）；STL 为逐件落床居中；GLB 仅预览（Y-up）。
- 输入非水密可能切件失败或布尔异常；先修复/换水密 STL。6GB 笔记本可跑（纯 CPU；200k 面约数秒–十余秒）。
- 未做：语义拆件（P3-SAM 依赖未解）、Bambu/Prusa 自动排盘/支撑、3MF 装配说明图、直接发打印机。

## 下一步

- P0-3 模板面板 + 一键同款（5 模板：手办化、抠图换背景、透明贴纸/表情包、产品图、3D 摆件）。
- P0-4 对话式工具路由（拆件/打印检查/抠图/换背景/改模一句话跑）。
- P0-6 P0-A 改模/版本接旧 UI；P1 语义拆件、多连接件模板、视频/表情包/高清放大。

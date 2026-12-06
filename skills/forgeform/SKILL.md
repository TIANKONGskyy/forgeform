---
name: forgeform
description: 在本机铸想 ForgeForm 中通过界面对应的选项与用户协作：出图、建模、导出 STL、选画质/模型、换对话；也能排查创作环境。
version: 1.0.0
---

## 能力速查

| 想做什么 | 选哪个 |
|---|---|
| 出图 | `gen_image` |
| 建模 / 生成 3D | `build_3d` |
| 导出 STL | `export_stl` |
| 上色 / 生成贴图 | 展开「一键处理当前模型」后选「生成贴图」 |
| 绑骨骼 / 精修模型 | 展开「一键处理当前模型」后选对应项 |
| 选图 / 上传参考图 | `library` → `pick_image` / `upload_image` |
| 换画质 / 模型 | `quality` / `model` |
| 新建对话 | `start_over` |
| 查看产物 | `show_outputs` |

## 怎么用

1. `GET /agent/choices`（带 `X-Agent-Token`）拿当前可选选项 —— 只列屏幕上真实可见的按钮；
2. `POST /agent/choose {"choice": "...", "payload": {...}}` 选一个；
3. 没 claim 先 `POST /agent/claim {"agent_id": "..."}`；
4. 二级菜单（library）先 `open_menu` 再选里面的项。

规则：只能选，不能自由发挥；界面上看不到的按钮不许调。

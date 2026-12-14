# 铸想能力目录

## 用户入口

Agent 模式顶部会显示能力卡片（`backend/capability_catalog.py`）：

- 基础：对话
- 生成：出图、3D 建模
- 输出：STL
- 办公：PPT、Word、Excel、网站
- 3D 后处理：骨骼绑定、贴图
- Agent：长期记忆、云端 API

卡片里有能力 id、工具名、示例、耗时，用户不必记命令。

## Agent / API 入口

```text
GET  http://127.0.0.1:7862/agent/capabilities
POST http://127.0.0.1:7862/agent/run
```

按能力直调：

```json
{"capability": "pptx", "goal": "做一份铸想 PPT"}
{"capability": "website", "goal": "做一个官网"}
{"capability": "chat", "goal": "介绍一下铸想"}
```

也可以给 `goal + mode`，让 Agent 自己选工具。

## 能力清单

| id | 工具 | 输出 |
|---|---|---|
| chat | answer | 文本 |
| image | generate_image | 图片 |
| mesh | generate_3d | GLB |
| stl | export_stl | STL |
| pptx | make_pptx | PPTX |
| docx | make_docx | DOCX |
| xlsx | make_xlsx | XLSX |
| website | make_website | HTML/CSS |
| rig | rig_model | 带 skin 的 GLB |
| paint | paint_model | 带贴图 GLB |
| memory | SQLite | facts |
| cloud | agent_cloud | 云端规划 |

所有生成/后处理都在本地；云端只做规划，文件不出本机。

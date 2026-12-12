# Agent 的上下文 / 记忆 / 技能 / 工具放哪

## 原则

显存只放**模型权重 + KV Cache**；事实、历史、技能说明、工具定义都不常驻显存。

| 内容 | 存放 | 何时进 prompt |
|---|---|---|
| 模型权重 | GPU 显存（Ollama/llama.cpp） | 常驻 |
| KV Cache | GPU 显存，8K 上下文 | 推理时 |
| 事实/偏好 | `runtime/agent-memory.sqlite` → `facts` | 按关键词 + 最近 5 条 |
| 历史对话 | 项目 `conversation` + SQLite `turns` | 最近 8 轮 |
| 技能（SKILL.md） | SQLite `skills`（name/description/body） | 命中关键词取 3 条 |
| 工具定义 | 代码 `backend/agent.py::TOOLS` | 每轮压缩后放 prompt |
| 工具结果 | 项目状态/日志/文件 | 只回填结论 |

## 当前模型

`agent` 默认走本地 Ollama `qwen3.5:4b-q4_K_M`：

- 4.2B Q4_K_M，实测 Ollama 占用 **4.33 GB VRAM**，8K 上下文；
- 6 GB 笔记本放得下，剩约 1.7 GB 给系统/桌面；
- 4B 比 2B 的规划更稳；纯对话热态约 0.7 s，规划约 2.2 s（本机 V100 基线）。

模型不可用时 `describer.resolve_model()` 自动回退到已装的 2B/其它模型。

## 维护

```powershell
python -c "from backend.agent_memory import index_skills; print(index_skills())"
```

删除测试记忆：

```python
import sqlite3
c = sqlite3.connect(r"runtime/agent-memory.sqlite")
c.execute("delete from facts")
c.commit()
```

> 工具不是“放进显存”，而是按轮拼进 prompt；真正占显存的只有模型和 KV。

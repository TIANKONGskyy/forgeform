# 铸想 Agent 专用输入/输出接口

默认 `http://127.0.0.1:7862`，stdlib HTTP，不依赖 Gradio。

## 输入

```json
{
  "goal": "做一份介绍铸想的 PPT",
  "mode": "auto|chat|image|3d|office|website",
  "project": "可选，历史对话组目录名",
  "artifact": {"kind": "pptx", "title": "...", "slides": []},
  "context": {}
}
```

- `chat`：只对话，不执行工作流；
- `office` / `website`：用 `artifact` 的结构化内容生成 PPT/Word/Excel/网站；
- `auto`：走 Agent 规划（可能出图/建模）；
- `artifact.kind`：`pptx` / `docx` / `xlsx` / `website`。

## 输出

```json
{
  "ok": true,
  "status": "done",
  "job_id": "sync_...",
  "output": {
    "reply": "...",
    "artifacts": [{"kind": "pptx", "path": "...", "files": ["..."]}],
    "images": [],
    "glb": null,
    "project": {"folder": "..."}
  }
}
```

## 端点

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/agent/health` | 探活 |
| GET | `/agent/schema` | 输入/输出 JSON Schema |
| POST | `/agent/run` | 同步执行，返回 output |
| POST | `/agent/jobs` | 异步提交，返回 job_id |
| GET | `/agent/jobs/<id>` | 查询异步状态/输出 |
| GET | `/agent/cloud` | 云端接口状态 |
| POST | `/agent/cloud` | 配置云端 base_url/model/api_key，可带 `probe` |
| POST | `/agent/cloud/test` | 最小请求探活 |
| POST | `/agent/cloud/off` | 回到本地模型（工具仍本地） |

### 本地 / 云端边界

- 本地：`provider=openai/ollama`，只用铸想内部工具（出图、建模、Office、网站），不接 Agent Pro 的 PC 控制。
- 云端：`provider=remote`，云端模型只负责**规划**；所有工具仍在本地执行，
  文件不出本机。密钥走 `.secrets`（DPAPI），不写 config。

## 示例

```powershell
curl http://127.0.0.1:7862/agent/run `
  -H "Content-Type: application/json" `
  -d '{"goal":"做一份铸想 PPT","mode":"office","artifact":{"kind":"pptx","title":"铸想","slides":[{"title":"介绍","bullets":["本地建模"]}]}}'
```

有 `FORGEFORM_AGENT_TOKEN` 时，写请求需 `X-Agent-Token`。

产物目录：`outputs/agent/<标题-时间>/`。

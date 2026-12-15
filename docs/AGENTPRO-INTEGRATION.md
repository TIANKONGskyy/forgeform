# Agent Pro 能力集成到铸想（v5.12.0）

## 集成方式

不是把 Agent Pro 2.x 作为独立进程挂进来，而是把 Agent Pro 的原生工具**内置为铸想 Agent 的本地工具**：
同一套计划/执行/白名单链路（`backend/agent.py` → `backend/conversation._execute_plan`），
同一套 UI 能力卡片与既有对话入口。需要独立桌面/浏览器自动化时仍可安装 Agent Pro 客户端。

## 已集成工具（19 个）

| 类别 | 工具 |
|---|---|
| 本机文件 | `pc_list`、`pc_read`、`pc_write`、`pc_patch`、`pc_mkdir` |
| 桌面 | `pc_apps`、`pc_screenshot` |
| 终端（默认关闭） | `run_shell` |
| 网页 | `web_fetch`、`web_search` |
| 文档阅读 | `read_docx`、`read_pptx`、`read_xlsx`、`read_pdf` |
| 记忆/技能 | `memory_add`、`memory_search`、`skill_list`、`skill_read` |
| 状态 | `agentpro_status` |

别名：`list_files`、`read_text`、`write_text` 映射到对应 `pc_*`。

## 安全边界

- **读白名单**：用户主目录、桌面/文档/下载、`D:\myagent`、`D:\ZYKT-studio`、
  `D:\ComfyUI-New`、`D:\AI-Workshop`、`D:\models`。
- **写白名单**：桌面/文档/下载，以及铸想 `outputs`、`projects`、`workspace`；
  不允许写铸想代码/配置/密钥；`config.json`、`.env`、`.secrets`、token 文件任何路径都拒绝。
- 路径 `resolve()` 后校验，防 `..`/符号链接越界；单次读写限 1–2 MB。
- 写/改文件前自动生成 `.bak-时间戳` 备份；写入用临时文件 + `os.replace`。
- `web_fetch` 只允许公开 http/https，拒绝 localhost/私网/链路本地/保留地址。
- `run_shell` 默认关闭；需在「本地工具与诊断」勾选开启，且调用时 `confirm=true`；
  命令 1–60 秒超时，输出截断。
- `pc_screenshot` 默认保存到 `outputs/agentpro/`；响应不含密钥。

## 对话用法

确定性路由（不依赖 2B 模型是否选对工具）：

- “列一下桌面文件 / 把桌面文件列出来” → `pc_list`
- “看看现在开着哪些应用” → `pc_apps`
- “截个屏” → `pc_screenshot`
- “读一下 `D:\...\报告.docx`” → `read_docx`
- “搜索网页 …” → `web_search`
- “Agent Pro 现在能做什么” → `agentpro_status`
- “有哪些技能” → `skill_list`
- “记住 …” → `memory_add`

其他（写文件、改文件、抓网页、运行命令等）由 LLM 从 43 个工具中选择；`run_shell` 需先开启。

## UI

- 「本地工具与诊断」新增 **Agent Pro 能力**说明与能力卡片（11 张）。
- 新增 **Pro 能力** 按钮，显示本机 Agent Pro 安装/原生工具/终端开关状态。
- 新增 **允许 Agent 运行本机 PowerShell** 复选框，写 `config.json → agent.allow_shell`，默认关闭。

## 未集成

Agent Pro 2.x 的 MCP/插件市场、浏览器自动化、图片/视频素材搜索、视频生成、语音等仍在独立客户端；
本次只集成 PC/文件/桌面/网页/文档/记忆/技能/终端核心层。

## 验证

- `tests/test_agentpro_tools.py`：9 passed（文件读写/备份/patch/越界拒绝、终端开关+confirm、
  网页私网拒绝+HTML 清洗、搜索解析、docx/pptx/xlsx 读取、记忆/技能、确定性路由）。
- 相关 Agent 测试 174 passed。
- 真实 UI：`列一下桌面文件` 走 `pc_list`，输出 `C:\Users\mac\Desktop：100 项`；`Pro 能力` 按钮/复选框存在。
- 本地全量回归见 `RELEASE-5.12.0.md`。

# 本机增强能力（v5.15.0）

独立 Agent Pro 客户端/安装包/下载模块已从铸想移除；不再检测本机 Agent Pro、不再提供
`ZYKT-Agent-Pro-Setup-*.exe` 下载、不再有独立版入口。原先集成进铸想 Agent 的原生本机能力保留，
统一称为**本机增强**，与出图/建模/办公/网站共用同一对话与动作框架。

## 能力（19 个工具，默认内置）

| 类别 | 工具 |
|---|---|
| 本机状态 | `local_status` |
| 文件/目录 | `pc_list`、`pc_read`、`pc_write`、`pc_patch`、`pc_mkdir` |
| 应用/屏幕 | `pc_apps`、`pc_screenshot` |
| 网页 | `web_fetch`、`web_search`（certifi CA、Bing 主源 + DDG 回退） |
| 文档读取 | `read_docx`、`read_pptx`、`read_xlsx`、`read_pdf` |
| 记忆/技能 | `memory_add`、`memory_search`、`skill_list`、`skill_read` |
| 终端 | `run_shell`（默认关闭；需设置开启 + `confirm=true`） |

- 只读根：用户主目录/桌面/文档/下载、铸想目录、`D:/myagent`、`D:/ZYKT-studio`、模型/ComfyUI 目录。
- 只写根：桌面/文档/下载/铸想 outputs 等；覆盖与 patch 自动备份；禁止路径穿越与私网 URL。
- 截图默认保存 `outputs/local_tools/`（旧 `outputs/agentpro/` 目录可手动清理）。
- 对话触发：列桌面文件、截屏、看应用、读 `*.docx/*.pptx/*.xlsx/*.pdf`、搜/抓网页、看技能、记住事实、查本机能力等确定性路由；复杂请求由 LLM 规划。

## UI

- 面板：「本地工具与诊断」。
- 按钮：「本机能力 / 状态 / 体检 / 检查更新 / 验证」；无“下载 Agent Pro”、无“Pro 能力”。
- 能力卡片分组：**本机增强**（11 张）。
- 终端开关：`local_shell`，默认关闭。
- 本机能力输出：`local_tools_out`。

## 结构

| 文件 | 作用 |
|---|---|
| `backend/local_tools.py` | 19 个内置工具、白名单/备份/权限、`local_status` |
| `backend/capability_catalog.py` | 能力卡片（分组：本机增强） |
| `backend/agent.py` | 工具注册、compact prompt、确定性路由（`_local_tools_intent`） |
| `backend/plan_schema.py` | 动作白名单（`local_status` 等） |
| `backend/conversation.py` | 执行本地工具动作 |
| `app.py` / `ui/layout.py` | 本机能力 UI 与 ForgeForm 运维按钮 |
| `tests/test_local_tools.py` | 19 工具/权限/终端/路由测试 |
| `tests/test_agentpro_removed.py` | 独立 Agent Pro 已移除的守卫 |

## 已移除

- `backend/agent_pro.py`（本机 Agent Pro 检测、下载 URL）
- `tools/agentpro_web_templates.py`（Agent Pro 插件）
- `docs/AGENTPRO-INTEGRATION.md`、`docs/AGENTPRO-WEB.md`
- ForgeForm UI 的「Pro 能力」「下载 Agent Pro」与 `agent_pro` 状态检测
- 站点 `ZYKT-Agent-Pro-Setup-2.0.9.exe`、`agent-pro-latest.json`、manifest 的 `agent_pro`

## 验证（2026-12-16）

- 定向：`test_local_tools.py` 9 项、`test_agentpro_removed.py` 3 项、`test_modes_agent.py` 等通过。
- 对话：`列一下桌面文件` → `pc_list`；`截个屏` → `pc_screenshot`；`读一下 …docx` → `read_docx`；
  `本机增强现在能做什么` / 旧问法 `Agent Pro 现在能做什么` → `local_status`（不再查独立模块）。
- 全量测试与实装验证见 `outputs/audit/2026-12-16/RELEASE-5.15.0.md`。

## 安全边界

- 终端默认关闭；开启后仍需每条命令 `confirm=true`；高风险。
- 写操作仅白名单目录、自动备份；不执行任意路径。
- `web_fetch` 拒绝本机/内网/保留地址。
- 不读取/上传密钥；`config.json` 等敏感文件不进入可写/可读白名单（`config.json` 拒读，另有测试）。

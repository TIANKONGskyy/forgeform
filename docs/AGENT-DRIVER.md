# 铸想本地驱动 Agent（安装 / 修改 / 使用）

> 2026-12-08。给本机 Agent（ZYKT Agent Pro、MCP 客户端、或人）一个稳定入口，
> 驱动铸想完成 **安装 → 体检 → 使用 → 修改 → 验证 → 更新**。
> 所有动作都是固定命令，不接受任意 shell。

## 一、入口

在铸想仓库根目录（本机开发副本 `D:\ForgeForm`，安装副本 `D:\铸想`，开源仓库 `D:\ForgeForm-oss`）：

```powershell
cd D:\ForgeForm    # 换成你的仓库/安装目录
.venv\Scripts\python.exe tools\forgeform_agent.py <子命令>
```

每个子命令只输出**一个 JSON 对象**，过程日志走 stderr，便于 Agent 解析。

| 子命令 | 作用 | 安全门 |
|---|---|---|
| `status` | 版本、7860/7861 端口、venv、Agent token | 只读 |
| `doctor` | `doctor.py --json` 11 项 + `capability_doctor.py` 5 项 | 只读，约 10 s |
| `setup` | 一键装齐：默认只出计划 | 真装必须 `--confirm`；默认 dry-run |
| `update` | 检查更新：默认只检查 | 自动更新必须 `--auto --confirm` |
| `repair` | ComfyUI / GPU / 队列 / 日志自愈 | 有副作用，先看输出 |
| `verify` | `tools/verify.py --fast`（152/152） | 只读守门，约 1–2 min |
| `launch` | 启动创作空间并等 7860 端口 | 会起进程 |
| `config get/set` | 读/改 `config.json`，自动备份 | 密钥字段不可写、不回显 |

## 二、示例

```powershell
# 体检
.venv\Scripts\python.exe tools\forgeform_agent.py doctor

# 只看装齐计划（不动磁盘）
.venv\Scripts\python.exe tools\forgeform_agent.py setup

# 真装（危险，先确认计划）
.venv\Scripts\python.exe tools\forgeform_agent.py setup --confirm

# 检查更新
.venv\Scripts\python.exe tools\forgeform_agent.py update

# 验证
.venv\Scripts\python.exe tools\forgeform_agent.py verify

# 改画质默认值（自动备份）
.venv\Scripts\python.exe tools\forgeform_agent.py config set quality 标准
```

## 三、Agent 侧工具（ZYKT Agent Pro）

| 工具 | 对应 |
|---|---|
| `forgeform.status` | 通道 + 驱动状态 |
| `forgeform.doctor` | 体检 |
| `forgeform.setup` | 装齐（`dry_run` 默认 true） |
| `forgeform.update` | 查/装更新 |
| `forgeform.repair` | 自愈 |
| `forgeform.verify` | 产品守卫 |
| `forgeform.launch` | 启动 |
| `forgeform.config` | 读/改配置 |

“修改代码”仍走 Agent Pro 的 `pc_patch` / `pc_write`（权限 execute），改完必须跑
`forgeform.verify` 或 `forgeform.doctor` 验收。

## 四、实测（2026-12-08）

| 项 | 结果 |
|---|---|
| 驱动 `status` | 0.2–3.2 s，版本 4.6.21，7860 未启动 |
| 驱动 `doctor` | 9.6 s，11 项 / 1 项失败（ComfyUI 配置占位符）/ 5 项能力 |
| 驱动 `update` | 6.8–18.9 s，发现 4.6.22（当前 4.6.21） |
| 驱动 `setup`（dry-run） | 3.3 s，“已经能用，不需要再装” |
| 驱动 `verify --fast` | **152/152 passed** |
| 驱动 `config set/get` | 1.0 → 0.2 → 恢复，自动备份 `config.json.bak-agent-*` |
| Agent 真实对话 | 2 步（doctor + update）给出准确的缺口与版本结论 |

## 五、坑

- **不要用系统 Python**：铸想工具依赖 `.venv`，驱动脚本已优先用 `.venv\Scripts\python.exe`。
- **`--confirm` 是真装**：误触会下载数 GB 模型；先跑不带 confirm 的计划。
- **更新后先 `app.build()`**：`python -c "import app; app.build()"`，再 `verify --fast`。
- **启动 7860 会占端口**：先 `status` 看是否已在跑。
- **改 config 会重写格式**：驱动会先备份，出问题用备份覆盖回去。

---
name: forgeform-operator
description: 打开/更新/安装/校验/操作铸想 ForgeForm（本地 Gradio 应用，默认 127.0.0.1:7860）。
  当用户说「打开铸想」「更新铸想」「装模型/装依赖」「校验一下」「让 Agent 用铸想出图/建模」时使用。
  也覆盖 Agent 通道（/agent/*）、MCP、日志与常见启动故障。
---

# 铸想 ForgeForm 操作手册（给 Agent）

## 0. 一句话路径
- 安装目录：`D:\ForgeForm-oss`（源码/开发），`D:\ForgeForm`（安装副本）
- 创作空间（用户界面）：**http://127.0.0.1:7860**（端口由 `FOUNDRY_PORT` 决定）
- 安装控制台（Studio）：**http://127.0.0.1:7861**
- Python：`.venv\Scripts\python.exe`（3.12）；ComfyUI 在 `D:\ComfyUI-New`，端口 8188

## 1. 打开（最常用）——开的是 **桌面 App 窗口**，不是网站

铸想的正常形态是 pywebview 桌面窗口（标题：铸想 ForgeForm，带自己的图标）。
`http://127.0.0.1:7860` 只是**调试用的回退**，不要当成产品形态交付。

```powershell
# 首选：桌面快捷方式 / 启动.bat（splash → start.ps1）
Start-Process 'D:\ForgeForm-oss\启动.bat'

# 已有实例在跑：直接开桌面窗口（实测 0.9 秒）
& 'D:\ForgeForm-oss\.desktop-venv\Scripts\pythonw.exe' 'D:\ForgeForm-oss\tools\desktop_window.py' 7860

# 只想快速验证服务在不在（不是交付形态）
(Invoke-WebRequest http://127.0.0.1:7860/healthz -UseBasicParsing).Content
```
- 判据：任务管理器里出现 `pythonw.exe` 且窗口标题是「铸想 ForgeForm」；
- `healthz` 返回 `{"version": "...", "comfy": {"up": true}}` 就是后台活着；
- 首屏 Gradio 渲染 10–30 秒，不是卡死；关窗口不会停后台服务。

## 2. 手动起（不经快捷方式）
```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'app.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }     # 先清旧实例（多实例会抢 7860）

$env:PYTHONPATH=''; $env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; $env:FOUNDRY_PORT='7860'
Start-Process 'D:\ForgeForm-oss\.venv\Scripts\python.exe' -ArgumentList '-u','app.py' `
  -WorkingDirectory 'D:\ForgeForm-oss' -WindowStyle Hidden `
  -RedirectStandardOutput 'D:\ForgeForm-oss\logs\app-run.log' `
  -RedirectStandardError  'D:\ForgeForm-oss\logs\app-run-err.log'
```
日志：`logs\app-run.log` / `logs\app-run-err.log` / `logs\launcher.log`。

## 3. 更新
```powershell
cd D:\ForgeForm-oss
git pull --ff-only                         # 源码更新
Start-Process 'D:\ForgeForm-oss\tools\bootstrap.py' -ArgumentList '--auto-update'   # 安装副本更新
```
- 版本文件 `VERSION`；发布走 tag：`git tag vX.Y.Z && git push origin vX.Y.Z`（GH Actions 出 zip）。
- 网络：GitHub 直连不稳时用 `https://gh-proxy.com/https://api.github.com/...` 查 release。
- 更新后**必须重启** app 才生效（否则旧进程仍响应 7860）。

## 4. 安装依赖 / 模型（Studio）
1. 打开 http://127.0.0.1:7861 ；
2. 「基础环境与推理组件」→ PyTorch / 推理依赖；
3. 「图片与建模模型」→ 选模型下载；
4. 失败点「继续安装 / 重试此任务」，日志在同页；
- 命令行诊断：`.venv\Scripts\python.exe -m backend.torch_install --check`
- 建模组件 hy3dgen 从 **PyPI 镜像** 装（`hy3dgen==2.0.2`），依赖：omegaconf/einops/pygltflib/opencv-python/pymeshlab/xatlas/ninja/pybind11/tqdm/trimesh/scikit-image/uvicorn。
- 下载多路径兜底：PyPI → gh-proxy → ghfast.top → codeload → github；同源重试 3 次（只重试瞬时错误）。

## 5. 校验
```powershell
$env:PYTHONPATH=''; $env:PYTHONIOENCODING='utf-8'
cd D:\ForgeForm-oss
D:\miniconda3\python.exe -m pytest -q              # 全量测试（约 950 条）
D:\miniconda3\python.exe tools\verify.py           # 更全的产品守卫
D:\miniconda3\python.exe tools\gen_agent_skills.py --check   # agent 能力表是否与注册表一致
```
通过标准：`pytest` 全绿；`/agent/state` 能返回 `project.phase` 与 `regions`。

## 6. 用 Agent 通道操作铸想（人机同路）
```powershell
# 选实例并占用（一个实例同时只归一个 Agent）
(Invoke-WebRequest http://127.0.0.1:7860/agent/instances -UseBasicParsing).Content
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/claim -ContentType application/json `
  -Body '{"agent_id":"my-agent"}'

# 看能力与状态
Invoke-RestMethod http://127.0.0.1:7860/agent/actions
Invoke-RestMethod http://127.0.0.1:7860/agent/state

# 走完一条链：需求 → 出图 → 建模 → STL
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/act -ContentType application/json `
  -Body '{"action":"chat.set_requirement","args":{"text":"一个蓝色陶瓷小猫摆件"}}'
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/act -ContentType application/json `
  -Body '{"action":"actions.generate_image"}'
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/act -ContentType application/json `
  -Body '{"action":"actions.build_3d"}'
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/act -ContentType application/json `
  -Body '{"action":"actions.export_stl"}'

# 让界面跟着动（高亮/滚动）
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/focus -ContentType application/json `
  -Body '{"region":"actions","action":"btn_model"}'

# 用完释放
Invoke-RestMethod -Method Post http://127.0.0.1:7860/agent/release -ContentType application/json `
  -Body '{"agent_id":"my-agent"}'
```
规则：只能调 `/agent/actions` 里列出的动作；二级菜单（library/install）先 `/agent/menu` 展开；错误码 404 未知动作、409 菜单未展开、422 参数不合 schema、403 当前阶段按钮不可见。

## 7. MCP（让别的 Agent 直接挂载）
```json
{"mcpServers":{"forgeform":{"command":"D:\\ForgeForm-oss\\.venv\\Scripts\\python.exe",
  "args":["D:\\ForgeForm-oss\\tools\\forgeform_mcp.py"],
  "env":{"FORGEFORM_PORT":"7860","FORGEFORM_AGENT_ID":"my-agent"}}}}
```

## 8. 常见故障
| 现象 | 原因 | 处理 |
|---|---|---|
| 双击几分钟没窗口 | 7860 已有旧实例 / Studio 端口被占 / 更新检查卡网络 | 先探活 `healthz`；清 `app.py` 进程后重开；看 `logs\launcher.log` |
| 页面白屏 | Gradio 首屏要 10–30 s；或 JS 报错 | 等；F12 看 console；换 Edge 新窗口 |
| `exit code 1` 装组件 | 依赖缺轮子/网络 403 | 看 Studio 日志尾；PyPI 镜像优先；`torch_install --check` |
| 出图报 CUDA 不可用 | 驱动/torch 版本不匹配 | `.venv\python -m backend.torch_install --check`，重装 cu126 |
| 建模很慢/卡 | 6 GB 机器 + 高质量档 | 用「快速」；确认 HD 重绘已关 |
| 两个 Agent 抢同一实例 | 未 claim | `claim`/`release`；不同 Agent 用不同 `FOUNDRY_PORT` |

## 9. 关键文件
- `app.py`（UI 接线，14 个输出的 `_update_ui` 契约）
- `backend/agent_ui/`（registry / dispatch / actions / instance / events）
- `agent/tools.json`、`agent/skills/*`、`agent/tutorials/*`（自动生成，勿手改）
- `logs/agent-ops.jsonl`、`logs/agent-ops-<port>.jsonl`、`logs/agent-tutorial.jsonl`

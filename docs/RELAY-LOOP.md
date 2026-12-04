# 双端循环：笔记本采集 → 服务端改铸想 → 笔记本装新版 → 再采集

> 2026-12-03 落地。用到三样已有/新增的东西：zykt.space 上的 ① 诊断摘要接收端
> （只读白名单统计，铸想 Studio 里的「上传诊断」按钮）、② `/api/relay` 双向信箱
> （release 通知 + 原始日志包），以及 `tools/relay.py` 这个两端共用的客户端。

## 一、两条通道各管什么

```
笔记本 (DeepSeek Harness)                      服务端 (改代码的这一侧)
┌────────────────────────┐                   ┌──────────────────────────┐
│ 铸想 Studio「上传诊断」 │──① 摘要(≤16KB)──▶ │ zykt.space /v1/diagnostics│
│                        │                   │  → 本机 127.0.0.1:18761   │
│                        │                   │  → %LOCALAPPDATA%\ForgeFormDiagnostics\*.json
│ tools/relay.py report  │──② 日志包(≤8MB)─▶ │ /api/relay (+blob)        │
│   或 loop              │◀─ release 通知 ───│ python tools/relay.py release --version X
└────────────────────────┘                   └──────────────────────────┘
        │  看到新版本 → tools/bootstrap.py --auto-update → tools/auto_setup.py
        └──────────────── 再上报，回到第一行 ────────────────────────────┘
```

- **① 诊断摘要**：铸想自带（`backend/diagnostic_client.py`）。只含**条件计数/阶段/包名**，
  没有原始日志、路径、密钥。站点上的 `/v1/diagnostics` 只做转发，落盘在服务端本机。
- **② 信箱**：`/api/relay`（消息，≤64KB）+ `/api/relay/blob`（附件，≤32MB）。双向，
  用来传原始日志包和发版通知。两端都只凭 `RELAY_TOKEN` 认证，不碰站点登录态。

## 二、令牌在哪（两把，别混）

| 用途 | 位置 | 谁用 |
|---|---|---|
| 诊断摘要上传 | `%LOCALAPPDATA%\ForgeFormDiagnostics\upload-token.txt`（服务端本机，64 字符） | 笔记本 Studio 的「上传诊断」弹窗：地址填 `https://zykt.space`，令牌粘这把 |
| 信箱 | `D:\ZYKT-studio\data\relay\token.txt`（服务端本机，48 字符） | 两端的 `RELAY_TOKEN` 环境变量 |

> 令牌不进仓库、不进聊天记录；换令牌 = 改文件 + 重启站点（信箱）或重启接收器（诊断）。

## 三、笔记本侧（一次性配置 + 常驻循环）

**最省事：写一个本地配置文件**（v3.46.2 起支持，`runtime/` 不入库），之后命令就很短：

```powershell
cd C:\Users\<你>\ForgeForm
@{ url = "https://zykt.space"; room = "forgeform-loop"; token = "<48 字符信箱令牌>" } |
  ConvertTo-Json | Set-Content -Encoding UTF8 runtime\relay.json

python tools\relay.py report --node laptop --note "首轮"
python tools\relay.py loop --node laptop --interval 120    # 常驻循环
```

也可以改用环境变量（v3.46.1 起都行）：

```powershell
$env:RELAY_TOKEN = "<48 字符的信箱令牌>"
$env:RELAY_URL   = "https://zykt.space"     # 默认就是它，可省
$env:RELAY_ROOM  = "forgeform-loop"         # 默认就是它，可省
python tools\relay.py loop --node laptop --interval 120
```

担心 `config.json` 里的本机路径：加 `--no-bundle`（只发摘要，不传日志包）。

## 四、服务端侧（这一侧就是我）

```powershell
cd D:\ForgeForm-oss
$env:RELAY_TOKEN = (Get-Content D:\ZYKT-studio\data\relay\token.txt -Raw).Trim()

python tools\relay.py inbox --since 0          # 看新消息（有游标文件，重复跑不会刷旧消息）
python tools\relay.py fetch --name report-3.46.0-20261203-225613.zip --out D:\handoff
# …读包、改代码、测试、commit、发版…
python tools\relay.py release --version 3.46.1 --note "torch 走国内镜像；安装器修复"
```

**标准验证套件**（笔记本侧跑，结果自动打包上报）：

```powershell
# 对话 ×3 + 出图 快速/标准 + 可选 3D；GPU ≥85°C 直接不跑
python tools\relay.py verify --node laptop --with-3d --note "3.47.6 复验"
```

它固定采集：耗时、字数、是否空、**实际** `guidance_scale`/`scheduler`/步数、图片字节数，
打成 `verify-<版本>-<时间>.zip` 上传，并在信箱里留一条 `kind=verify`。
比"每轮手写探针"可靠 —— 之前 CFG 记错就是这么来的。

诊断摘要那一路直接看目录：

```powershell
Get-ChildItem $env:LOCALAPPDATA\ForgeFormDiagnostics\*.json |
  Sort-Object LastWriteTime -Descending | Select-Object -First 5
```

## 五、一轮的完整时序

1. 笔记本 `relay.py loop` 起来 → 发 `#N report`（带日志包）；
2. 服务端 `inbox` 看到 `#N` → `fetch` 取包 → 复现、改代码、跑测试；
3. 服务端 commit + tag → GitHub Actions 出 release；
4. 服务端 `release --version 新版本` → 信箱 `#N+1`；
5. 笔记本轮询到 `#N+1`，版本比本地新 → `tools/bootstrap.py --auto-update --quiet`
   （merge，保留 config/models/outputs）→ `tools/auto_setup.py`（补齐缺的组件）→ 回 1。

失败不会被吞：更新失败时 `loop` 退出码 2，并打印最后一段输出；装齐失败同理。
下一轮人工处理或者直接重跑 `loop` 即可（下载有断点）。

## 六、给笔记本上 DeepSeek Harness 的提示词

把下面这段原样粘给它（把 `<48 字符令牌>` 换成真令牌）：

```
你是笔记本这台机器上的运维 agent。每次运行按下面顺序做，不要跳步：

1. cd C:\Users\<你>\ForgeForm
2. $env:RELAY_TOKEN = "<48 字符令牌>"; $env:RELAY_URL = "https://zykt.space"
3. python tools\relay.py report --node laptop --note "本轮：<一句话说明机器当前状态>"
4. 服务端修好并发布后，信箱里会出现 kind=release 的消息。轮询：
   python tools\relay.py inbox --since <上次的 id> --wait 20
5. 看到 release 且版本比本地 VERSION 新 → 执行：
   python tools\bootstrap.py --auto-update --quiet
   python tools\auto_setup.py
6. 更新完回到第 3 步（报告新版本的状态），一直往复。

约束：
- 不要动 config.json / models / outputs（更新器会保留）；
- 安装/下载可以中断，重跑会续传；
- 任何一步失败：把命令、退出码、最后 20 行输出写进 --note 再上报，等人处理。
```

## 七、开机自启（笔记本侧，可选）

循环和铸想都要手动拉起的话，重启后全停。用任务计划程序挂两条即可（不需要管理员）：

```powershell
$root = "$env:USERPROFILE\ForgeForm"
$pyw  = "$root\.venv\Scripts\pythonw.exe"
# 1) 信箱循环，登录即起
schtasks /Create /TN "ForgeForm-Relay-Loop" /SC ONLOGON /RL LIMITED /F `
  /TR "`"$pyw`" `"$root\tools\relay.py`" loop --node laptop --interval 120"

# 2) 铸想本体（可选）：登录后 30 秒再起，避开开机高峰
schtasks /Create /TN "ForgeForm-App" /SC ONLOGON /RL LIMITED /F /DELAY 0000:30 `
  /TR "`"$root\启动.bat`""
```

查看/删除：

```powershell
schtasks /Query /TN "ForgeForm-Relay-Loop" /FO LIST
schtasks /Delete /TN "ForgeForm-Relay-Loop" /F
```

## 八、已知边界

- Cloudflare 隧道单请求约 100 秒上限，所以长轮询只有 20 秒、附件上限 32 MB；
- 站点 `/v1/diagnostics` 只转发到**本机** 18761 接收器，接收器没起时返回 503（不是 401）；
- 诊断摘要**没有回读接口**（设计如此：上传令牌只能提交，不能读），要读就去服务端目录；
- 信箱是文件存储（`D:\ZYKT-studio\data\relay\`），没有鉴权以外的限流 —— 只在可信网络里用。

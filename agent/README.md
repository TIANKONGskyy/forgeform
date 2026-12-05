# 铸想 ForgeForm · 本地 Agent 接入

> **场景：本地 Agent 驱动本地铸想。** 不是远程调用，也不需要鉴权/隧道。
> 一台机器可以同时跑多个铸想实例（不同 `FOUNDRY_PORT`），**一个实例归一个 Agent**：
> Agent A 用 7860，Agent B 用 7861，各管各的项目，互不打扰。


> 给另一台设备上的 Agent 用。不需要读源码，不需要看界面，全部走 HTTP。
> 服务地址：`http://<主机>:7860`（经隧道时把 7860 换成隧道域名；长动作注意 100 s 网关上限，见文末）

## 0. 选一个铸想实例
```bash
curl -s http://127.0.0.1:7860/agent/instances       # 本机所有实例：端口、PID、版本、谁在用
curl -s -X POST http://127.0.0.1:7860/agent/claim \
  -H 'Content-Type: application/json' -d '{"agent_id":"agent-a","note":"做猫摆件"}'
```
- 已被别的 Agent 占用 → `409`（先让对方 `release`）；
- 占用后 UI 顶部会显示「当前操作者：agent-a」；
- 用完 `POST /agent/release {"agent_id":"agent-a"}`。

## 0.1 确认版本与状态
```bash
curl -s http://127.0.0.1:7860/agent/state
```
返回里要有关键三样：
- `project.phase`：`empty / confirm / generating / selecting / 3d / stl`
- `buttons_visible`：现在界面上真正可点的按钮（`gen/model/stl/...`）
- `regions`：每个区域的动作清单与 `visible`

**规则：只能调 `/agent/state` 里 `visible: true` 的动作**，否则返回 403（说明当前阶段按钮不可用）。

## 1. 工具清单
```bash
curl -s http://127.0.0.1:7860/agent/actions          # 运行时的动作清单
cat agent/tools.json                                 # 离线工具描述（JSON-Schema）
```
`agent/tools.json` 可直接喂给支持 function calling 的模型；`name` 是工具名，`action` 才是要 POST 的动作 id。

## 2. 调一个动作
```bash
curl -s -X POST http://127.0.0.1:7860/agent/act \
  -H 'Content-Type: application/json' \
  -d '{"action":"chat.set_requirement","args":{"text":"一个蓝色陶瓷小猫摆件"}}'
```
返回 `{"ok":true,"result":{"output":{...}}}`。

## 3. 二级菜单（必须先展开）
`library`、`install` 在界面上是收起的：
```bash
curl -s -X POST http://127.0.0.1:7860/agent/menu -d '{"region":"library","open":true}'
```
不展开就调里面的动作 → `409 {"error":"menu_closed","need":["library"]}`。
`settings` 默认展开，可直接调 `settings.set_quality`。

## 4. 完整流程（实测过的顺序）
```bash
# 1) 写需求
curl -X POST .../agent/act -d '{"action":"chat.set_requirement","args":{"text":"一个蓝色陶瓷小猫摆件，简洁造型"}}'
# 2) 画质 / 模型
curl -X POST .../agent/act -d '{"action":"settings.set_quality","args":{"quality":"快速"}}'
curl -X POST .../agent/act -d '{"action":"settings.set_model","args":{"kind":"image","key":"z_image"}}'
# 3) 出图（本机实测 15.6 s）
curl -X POST .../agent/act -d '{"action":"actions.generate_image"}'
# 4) 建模（本机实测 453.7 s）
curl -X POST .../agent/act -d '{"action":"actions.build_3d"}'
# 5) 导出 STL（本机实测 24.7 s）
curl -X POST .../agent/act -d '{"action":"actions.export_stl"}'
# 6) 看产物
curl -s .../agent/state | python -c "import json,sys;print(json.load(sys.stdin)['data'])"
```

## 5. 看人的操作 / 让界面看到你
```bash
curl -s '.../agent/events?seq=0&wait=20'      # 长轮询：别人（人或 Agent）刚做了什么
curl -s '.../agent/activity?limit=20'         # 最近操作流水（含 actor=human/agent/tutorial）
curl -X POST .../agent/focus -d '{"region":"actions","action":"btn_model"}'   # 让界面跳转+高亮
```
你每次 `act` 都会：
- 在界面上高亮对应按钮（顶部浮层显示「Agent 正在执行：生成 3D」）
- 写入 `logs/agent-ops.jsonl`（人能回看）

## 6. 教程回放
```bash
curl -s .../agent/tutorials
curl -X POST .../agent/tutorial -d '{"action":"actions.build_3d"}'
```
会先自动展开前置菜单、再执行，并返回逐步轨迹（同时写 `logs/agent-tutorial.jsonl`）。

## 7. 出错怎么办
| 现象 | 含义 | 处理 |
|---|---|---|
| 404 | 动作不在注册表 | 只能调 `/agent/state` 里列出的 |
| 409 `menu_closed` | 二级菜单没展开 | 先 `/agent/menu` |
| 422 | 参数不合 schema | 按 `tools.json` 的类型/枚举改 |
| 403 | 当前阶段按钮不可见 | 看 `project.phase`，先完成前置步骤 |
| 500 | 执行出错 | 读 `logs/agent-ops.jsonl` 的 `error` |

打包现场回传：
```bash
python tools/agent_error_bundle.py --push
```
生成 `forgeform-agent-bundle-<时间>.zip`（版本 + state 快照 + 两个日志尾 + tools.json）并通过 relay 上传。

## 8. 并跑多个实例的注意事项
- 每个实例有自己的 `runtime/agent-instances/<port>.json`（身份 + 占用）与 `logs/agent-ops-<port>.jsonl`；
- 跨实例不要共用项目目录：不同实例的 `projects/` 同名会撞，建议每个实例独立安装或独立 `FOUNDRY_DATA`；
- 长动作（`build_3d` 本机实测 453.7 s）用 `/agent/events` 看进度，别死等 HTTP 响应。

## 9. 约束（重要）
- **一个实例同一时刻只归一个 Agent**（claim/release），这是防止两个 Agent 抢同一个项目的硬约束。
- **不允许跨级调用**：只能调注册表里的动作，不能请求内部函数；同一动作在哪个区域，就只能在那个区域调用。
- **Agent 能做的 = 人能点的**：两者走同一个 `dispatch`，返回结构一致。
- 每次动作都有日志，失败会带错误原因，别静默重试长动作（建模重复跑会白烧 GPU）。

# Agent 通道与双人（人 + Agent）协作方案 · 规划稿

> 状态：**规划，未实现**（2026-12-05）
> 目标：让 Agent 与人在同一台铸想上**同时操作**，能力与可见数据完全一致；
> Agent 看哪块数据、UI 就同步到哪块；Agent 点的按钮在界面上高亮；
> 能力自动导出成 skills / tools / 教程；跨设备可快速验证与纠错；
> **Agent 只能按"区域 → 按钮"分层调用，不能直接调深层函数，也不能跨级。**

---

## 一、要解决的问题（来自实际使用）

| # | 现状 | 目标 |
|---|---|---|
| 1 | Agent 只能靠模拟点击/截图，慢且脆弱 | 给 Agent 专用 HTTP 通道，能力与 UI 一致 |
| 2 | Agent 做了什么，人看不见 | UI 实时高亮 Agent 正在用的区域/按钮 |
| 3 | Agent 看不到人刚做了什么 | 统一操作日志（人 + Agent），Agent 可读 |
| 4 | Agent 容易"抄近路"调内部函数，绕过 UI 约束 | 分层注册表：只能调"区域内的动作" |
| 5 | 每个 Agent 都要重新学一遍怎么做 | 注册表自动生成 skills / tools / 教程 |
| 6 | 换设备验证成本高 | 一份 `/agent/*` HTTP 契约 + relay 上传错误包 |

---

## 二、核心设计：区域能力注册表（Region Capability Registry，RCR）

### 2.1 唯一事实源
新增 `backend/agent_ui/registry.py`（数据）与 `backend/agent_ui/dispatch.py`（执行）。
**UI 绑定和 Agent 调用读同一份注册表、走同一个 dispatch** —— 这是"能力完全一样"的根本保证。

```python
@dataclass(frozen=True)
class Action:
    id: str                 # "actions.generate_image"
    region: str             # 所属区域，决定"能在哪调"
    label: str              # 界面上看到的按钮名
    handler: str            # 指向真实处理函数（模块:函数）
    args: list[ArgSpec]     # 参数 schema（类型/必填/取值范围）
    effect: str             # 形态：patch_state / start_job / open_menu / navigate
    requires_open: list[str]  # 二级菜单：必须先展开的父级
    highlight: str           # 高亮时在 DOM 里选什么（elem_id）

@dataclass(frozen=True)
class Region:
    id: str                  # "chat" / "actions" / "settings" / "viewer" ...
    label: str
    parent: str | None       # 二级菜单的父区域
    visible_when: str        # 可见性条件（phase 表达式）
    state_query: str         # 该区域对外暴露哪些数据
```

### 2.2 区域划分（与现有 `elem_id` 一一对应）
| 区域 | 覆盖组件 | 对外数据 | 动作示例 |
|---|---|---|---|
| `chat` | chatbox、输入框、发送 | 对话历史、草稿 | `chat.send`、`chat.set_draft` |
| `actions` | 动作条 6 个按钮 | 当前可用动作 | `actions.generate_image`、`actions.build_3d`、`actions.export_stl` |
| `settings`（二级） | 画质、出图/建模模型 | 当前质量、模型、可用列表 | `settings.quality.set`、`settings.model.set` |
| `viewer` | 3D 预览、STL 卡片 | glb/stl 路径、尺寸 | `viewer.rotate`（仅读）、`viewer.open_file` |
| `library`（二级） | 作品库、产物选择 | 图片/模型列表 | `library.select`、`library.refresh` |
| `install`（二级） | 安装/环境 | 步骤、日志尾 | `install.resume`、`install.retry` |
| `capabilities`（二级） | 绑骨骼/贴图/精修 | 可用能力 | `capabilities.run` |

> 规则：**任何 `elem_id` 必须归属某个区域**；没有区域的组件 = 注册表缺项（CI 拦截）。

### 2.3 分层约束（防跨级）
- Agent 调用 `POST /agent/act {action_id, args}`。
- 服务端校验：
  1. `action_id` 必须是注册表里的**叶子动作**；
  2. `requires_open` 里的每个父级必须处于 `opened` 状态，否则返回
     `409 {"error":"menu_closed","need":["settings"]}` —— Agent 必须先 `settings.open`；
  3. 参数按 `args` schema 校验（类型/范围），不合规 `422`。
- **禁止**：注册表里不存在的函数调用、`eval`、直接请求内部模块。
- 反向校验：`dispatch` 只允许执行注册表里的 handler；handler 模块里出现"绕过 dispatch 的公开入口"由 CI 的 AST 检查拦截。

---

## 三、双人协作：状态、焦点、高亮

### 3.1 状态快照
`GET /agent/state` → 统一 `UIState`：

```json
{
  "project": {"folder": "...", "phase": "selecting"},
  "regions": {
    "actions": {"visible": true, "enabled": ["actions.build_3d"], "highlight": null},
    "settings": {"visible": true, "opened": false},
    "viewer":  {"visible": false, "data": null}
  },
  "data": {"candidates": [...], "selected": "...", "glb": null, "stl": null},
  "focus": {"region": "actions", "action": "actions.build_3d", "since": "..."}
}
```

### 3.2 焦点同步（Agent 看什么，UI 就跳什么）
- `POST /agent/focus {region, item_id?}` 更新服务端 `focus`，并广播事件。
- 前端注入脚本（Gradio `js=` 通道）订阅 `GET /agent/events`（SSE，25 s 心跳，兼容隧道 100 s 限制；
  断线自动降级为 2 s 轮询）：
  - `focus` → `document.querySelector('[data-agent-region=...]')?.scrollIntoView()`
  - 加 `data-agent-focus` 类（描边 + 呼吸动画），3 s 后淡出。

### 3.3 操作高亮
- Agent/教程执行动作前后各广播一次：
  `{"type":"action","action_id":...,"phase":"before|after","region":...,"elem":"btn_model"}`
- 前端：
  - `before` → 给目标按钮加 `.agent-pulse` + 顶部浮层「Agent 正在执行：生成 3D」
  - 二级菜单动作 → 先广播 `open_menu`，前端模拟展开动画，再高亮叶子按钮
  - `after` → 浮层变「完成 · 12.4 s」，高亮淡出
- 人操作时也广播（`actor:"human"`），Agent 通过 `/agent/events` 或日志能看到人在点什么。

---

## 四、日志与可观测

- `logs/agent-ops.jsonl`（单文件、按行、可 tail）：
  ```json
  {"ts":"...","actor":"agent|human","region":"actions","action":"actions.build_3d",
   "args":{"quality":"快速"},"result":"ok","duration_s":211.6,"output":{"glb":"...","faces":2689000}}
  ```
- 人的操作由现有 handler 统一打点（一处埋点，覆盖全部按钮）；
- Agent 侧读日志：`GET /agent/log?since=<cursor>&actor=human`；
- UI 侧「Agent 活动」小面板：最近 20 条（谁、点了什么、结果），失败标红。

---

## 五、能力 → skills / tools / 教程（自动生成）

`tools/gen_agent_skills.py` 从注册表生成，**不手写**：

```
agent/
  tools.json                 # 每个 Action 一个 JSON-Schema 工具
  skills/<region>/SKILL.md   # 每区域一份 agentskills 格式的说明
  tutorials/<action>.md      # 分步教程（打开哪个二级菜单 → 点哪个按钮 → 预期结果 → 怎么验证）
```

- `tools.json` 与注册表逐字段一致（id/label/args/requires_open）；
- `SKILL.md` 含：适用场景、前置条件（需先打开的菜单）、参数含义、成功判据、失败排查（错误码 → 处理）；
- **教程模式** `POST /agent/tutorial {capability}`：
  服务端按注册表回放动作序列（`highlight=true`），UI 显示「第 2/5 步：点『生成 3D』」，
  每步写入 `logs/agent-tutorial.jsonl`；Agent 学习 = 读 SKILL + 回放教程。

**同步强约束**：CI 校验 `registry ↔ tools.json ↔ SKILL.md` 三方一致；
任何 UI 改动（新增按钮/改参数）若不更新注册表，测试直接红。

---

## 六、跨设备验证与纠错

1. 其他设备上的 Agent 只需：`GET /agent/state` → 选动作 → `POST /agent/act` → 读 `result`；
2. 失败时把 `logs/agent-ops.jsonl` 尾部 + `/agent/state` 快照打成 zip，
   走现有 relay（`tools/relay.py upload`）传回，我方复现；
3. 我方修复后发版，对方 `relay loop` 自动更新，再用同一套 `/agent/act` 回归；
4. **验收口径**：同一动作在两端返回结构完全一致（契约测试）。

---

## 七、里程碑与验收标准

| 阶段 | 内容 | 验收 |
|---|---|---|
| **M1 注册表 + 无高亮通道** | registry / dispatch / `/agent/state` / `/agent/act`；把 36 处 Gradio 绑定改为走 dispatch | Agent 从"描述需求"到"导出 STL"全流程跑通；UI 手动操作结果与 Agent 调用**逐字节一致**（同一输出文件） |
| **M2 焦点 + 高亮 + 菜单** | `/agent/focus`、`/agent/events`(SSE)、前端注入、二级菜单 409 约束 | Agent 每步操作在 UI 上可见高亮；未展开菜单直接调叶子 → 稳定 409 |
| **M3 skills/tools/教程** | 生成器 + CI 三方一致性 + 教程回放 | 注册表覆盖率 100%；`/agent/tutorial` 能带着人走完 5 步 |
| **M4 跨设备验证** | relay 集成、错误包上传、活动面板 | 另一台设备上的 Agent 用生成的 tools 完成一次全流程并回传日志 |

每阶段都必须先**自己跑一遍**（真机 7860 + 真实产物），再进下一阶段。

---

## 八、风险与对策

| 风险 | 对策 |
|---|---|
| Gradio 事件模型限制（服务端无法"点"组件） | 不模拟 DOM：dispatch 直接调用与按钮**同一个 handler**，高亮只做视觉层 |
| SSE 被 CF 隧道 100 s 截断 | 25 s 心跳 + 断线改 2 s 轮询 |
| 人与 Agent 同时操作冲突 | 单项目串行锁：动作进入队列，UI 上显示「Agent 正在操作」；人可随时取消 |
| 注册表与 UI 漂移 | CI：elem_id 必须归属区域；registry ↔ tools.json ↔ SKILL.md 三方一致 |
| Agent 误用深层接口 | dispatch 白名单 + AST 检查 + 409 分层校验 |
| 教程变成"假步骤" | 教程每步都执行真实动作并校验效果，失败即中止 |

---

## 九、落地顺序（建议）

1. 冻结区域清单（本文第二节），给 50 个 `elem_id` 全部归类；
2. 写 registry（纯数据）+ dispatch（薄执行层），先只读（`/agent/state`）；
3. 接 `/agent/act`，从 3 个动作开始（`chat.send` / `actions.generate_image` / `actions.build_3d`）；
4. 铺满所有动作，改 36 处绑定走 dispatch；
5. 加焦点/高亮/菜单约束；
6. 生成 skills/tools/教程 + CI 一致性测试；
7. 接 relay 做跨设备验证闭环。

# 铸想 ForgeForm · 能力总览（2026-12-08）

> 这份文档是**单一事实源**：能力清单、当前已知问题、能力测试标准、UI 标准与开发标注规范。
> 其它文档（CAPABILITIES / MODELS / ISSUES-*）是历史记录，以本文为准。

---

## 一、能力清单

### 1.1 主链路（一键安装后开箱即用）
| 能力 | 入口 | 实现 | 状态 |
|---|---|---|---|
需求描述 | 对话框输入框 | `chat.set_requirement` → `ConversationManager` | ✅ |
提示词扩写 | 自动 | `describer`（有对话模型走 LLM，没有走模板 + 词表） | ⚠️ 无对话模型时降级为模板 |
出图 | 「生成图片」按钮 | `Pipeline.generate_image`（direct）或 ComfyUI 8188 | ⚠️ 见问题 1 |
选图 | 作品库 / 候选图 | `library.select` | ✅ |
参考图上传 | 上传按钮 | `library.upload` | ✅ |
3D 建模 | 「生成 3D」按钮 | Hunyuan3D（`hunyuan_mini` / `hunyuan21`） | ✅ |
底座切割 / 回正 / 居中 | 自动 | `backend/mesh_pose.py`（截面+鼓包+平底三判据） | ✅ |
3D 质量闸 | 自动 | 面数 / 连通块 / 水密检查 | ✅ |
STL 导出 | 「导出 STL」按钮 | `model_optimizer` + `pymeshfix` 兜底水密 | ✅ |
产物下载 | 文件卡片 | Gradio file 组件 | ✅ |

### 1.2 设置与时序
| 能力 | 说明 |
|---|---|
画质档位 | 快速 / 标准 / 高质量 / 极致（CFG、步数、分辨率联动） |
模型选择 | 出图模型、3D 模型（按本机已装模型过滤，缺模型时提示） |
模型驻留 | `runtime.keep_models`：显存够则并存，不够 LRU 卸载 |
生成前释放 | `_release_all_for_generation()`：卸 Ollama / Strata / 微调 / 本地常驻 → purge → gc×2 |
内存守卫 | `memory_guard.ensure_commit()` + `friendly_memory_hint()`（内存不足给人话 + 四步建议） |

### 1.3 扩展能力（「更多工具」面板 / 对话路由）
| 能力 | 模块 |
|---|---|
绑骨骼 | `capability_ui.do_rig` |
生成贴图 | `capability_ui.do_paint` |
精修模型 | `capability_ui.do_refine` |
动画 / 动作 | `capability_ui.do_motion` |
多视角生成 | `capability_ui.do_multiview` |
打印材质测试 | `PRINT-MATERIALS-TEST.md` |
Bambu 打印对接 | `backend/bambu_print.py` |

### 1.4 作品库与展示
| 能力 | 说明 |
|---|---|
原生作品库 | `backend/gallery.py`（读 `projects/`，缩略图 + GLB/STL 下载） |
3D 预览 | `#glb_viewer`（WebGL，无 WebGPU 也能用） |
Sidebar | `ui/sidebar.py` + `build_sidebar()` |

### 1.5 安装 / 更新 / 卸载
| 能力 | 说明 | 状态 |
|---|---|---|
一键安装 | `forgeform-setup.bat` / `forgeform-setup.zip`；默认装到**非 C 盘**（D 优先，≥30 GB） | ✅ |
依赖安装 | PyTorch（阿里云 pytorch-wheels 优先）+ pip（华为云 > 阿里云 > 北外 > 上交 > 官方） | ✅ |
多路径重试 | 同源 3 次（仅瞬时错误），失败换源 | ✅ |
并行下载 | `backend/parallel_download.py`：单文件 8 分片、多文件并发（实测 40.6 MB/s） | ✅ |
c10.dll 自愈 | `backend/torch_doctor.py`：干净 PATH → VC++ 补装 → 才重装 torch | ✅ |
更新 | `bootstrap.check_update`：直连 API → 代理 → releases/latest 重定向 → 页面抓取 | ✅ |
更新兜底下载 | release 资产不可达时改拉 codeload 源码包 | ✅ |
更新时自动关/开创作空间 | `studio.version_update`（terminate → update → launch） | ✅ |
一键卸载 | 数据 + venv + 模型 + 快捷方式 + `%LOCALAPPDATA%\ForgeForm` + **安装目录本身**（独立 finisher 进程收尾） | ✅ |
桌面窗口 | pywebview（WebView2），`.desktop-venv` | ✅ |
快捷方式 | 桌面 + 开始菜单，指向 `launch-gui.ps1`，无黑框 | ✅ |

### 1.6 Agent 通道（本地 Agent 驱动本地铸想）
| 能力 | 接口 |
|---|---|
能力注册表 | `backend/agent_ui/registry.py`（14 个动作） |
统一执行 | `POST /agent/act`（人/Agent 同一条 dispatch） |
选择题协议 | `GET /agent/choices` / `POST /agent/choose` |
文字屏 | `GET /agent/screen`（1 秒增量） / `POST /agent/say` |
窗口状态 | `POST /agent/window` |
同会话快照 | UI 组件 tick 写入（HTTP 直报一律 403） |
鉴权 | `X-Agent-Token`（`runtime/agent-token.txt`），默认拒绝 |
占用 | `POST /agent/claim` / `/agent/release`，一实例一 Agent |
日志 | `logs/agent-ops.jsonl` + `logs/agent-ops-<port>.jsonl` |
MCP | `tools/forgeform_mcp.py`（stdio，14 个工具） |

---

## 二、已知问题（2026-12-08 实测）

| # | 问题 | 影响 | 现状 / 处理方向 |
|---|---|---|---|
**1** | **默认出图模型 FLUX.1-dev 本机没有权重且连不上 Hub** | 出图 177 s 后失败（`Cannot find an appropriate cached snapshot folder`） | **必须修**：默认改用安装即就位的 `ssd1b`；缺模型/断网时自动回退到可用模型（ssd1b → ComfyUI Z-Image），不要干等 |
**2** | 无对话模型时提示词走模板 | 出图质量下降（早期「海盗船变白泥」） | 词表已补船/桅杆/船帆等 30+；仍建议装本地对话模型或改进模板 |
**3** | `.venv` 启动后实际监听端口的是系统 Python | “不依赖系统 Python”未真正达成 | 待查：仍需确认子进程为何回落（`--copies` 重建 venv 是候选方案） |
**4** | 创作空间滚动分段过多 | 滚轮在不同区块滚不同东西 | 已加“单一滚动”CSS（`ui/creative.css` 末尾 2026-12-08 段），**待真机确认** |
**5** | 快捷方式曾指向开发版 / 旧 AI-Workshop 占 7860 | 打开的是另一个程序 | 已加 `__forgeform_id` 身份校验；快捷方式已指向 `D:\ForgeForm` |
**6** | 4.4.1 曾因缺 `agent_ui_*` 组件打不开 | 严重：装上无法使用 | 已修；发版前必须跑 `import app; app.build()` |
**7** | 6 GB 机器「快速」档性价比低 | 耗时仅省 9.7 s，清晰度低 124% | 建议默认档位由「快速」改「标准」 |
**8** | `verify.py` 完整模式 >5 分钟 | CI 里容易超时 | 用 `--fast`（151/151） |
**9** | 安装包不携带 Python 运行时 | 首次启动依赖系统 Python 或自动建 venv | 安装器会自动建 venv；本次手工覆盖安装漏了这步 |

---

## 三、能力测试标准

### 3.1 发版前必过（任一不过不发版）
```powershell
# 1) 真入口构建
python -c "import app; app.build(); print('BUILD_OK')"
# 2) 全量测试（0 failed）
PYTHONPATH= PYTHONIOENCODING=utf-8 python -m pytest -q
# 3) 产品守卫
python tools/verify.py --fast        # 期望 151/151
# 4) 能力表与注册表一致
python tools/gen_agent_skills.py --check
# 5) 首页可访问
curl http://127.0.0.1:7860/     # 期望 200
```

### 3.2 功能验收（每项都要真跑，不看源码猜）
| 能力 | 验收标准 |
|---|---|
出图 | 15–40 s 内出 1 张 512² 图，`candidates ≥ 1`，图能打开 |
建模 | 40–300 s 内出 GLB（>1 MB），质量闸通过（面数、连通块 ≤ N） |
STL | 20 s 内出 STL，`watertight=True`（pymeshfix 兜底后） |
作品库 | 列出 ≥1 件，缩略图可见，GLB/STL 链接可下载 |
Agent 通道 | 无 token=401、有 token=200、隐藏按钮 403、未 claim 403 |
更新 | 能从 N 检测到 N+1 并完成合并，**更新后能重新打开创作空间** |
卸载 | 卸载后安装目录、快捷方式、`%LOCALAPPDATA%\ForgeForm` 全部消失 |
安装 | 默认装到非 C 盘；桌面 + 开始菜单快捷方式都在；双击出桌面窗口 |

### 3.3 性能基线（实测）
| 场景 | 数据 |
|---|---|
出图（ComfyUI Z-Image，本机 V100） | 13.6–15.6 s |
建模（hunyuan_mini，本机 V100） | 453.7 s |
STL 导出 | 24.7 s |
出图（笔记本 3060 6 GB，direct ssd1b） | 28.8 s（快速）/ 38.5 s（极致） |
并行下载（8 分片） | 40.6 MB/s |

---

## 四、UI 标准

### 4.1 布局
- 三栏：**左对话/创作列** + **右 Sidebar**（作品库、能力面板、画质与模型）；
- 顶部一行精简 header；创作区顶部是**五步流程轨**（需求→出图→选图→建模→导出）；
- 动作按钮条位于对话下方，按 phase 显示（`_buttons_for_phase`），**不留死路**。

### 4.2 滚动（2026-12-08 起）
- **整页单一滚动**：`body` 是唯一滚动容器；
- `#chatbox`、作品列表、Sidebar **高度自适应、不产生独立滚动**；
- 唯一例外：输入框 `#chat_input textarea`（`max-height:180px` 自滚）；
- `max-width:850px` 以下恢复分块滚动（小屏空间紧张）。

### 4.3 视觉
- 暗色底 `#0c1019`，panel `#141a27`，描边 `#273042`，强调青绿 `#9ce4da`；
- 圆角：面板 14–20px，按钮 10px；
- 字体：`Segoe UI` / `Microsoft YaHei`；
- 高亮：Agent 操作时按钮呼吸描边（`.ff-agent-pulse`）+ 顶部浮层。

### 4.4 交互
- 每个按钮必须有**明确可见的成功/失败反馈**（文案 + 产物卡片）；
- 失败必须说明**原因 + 下一步动作**（不是“退出码 1”）；
- 长任务必须显示进度；（自动建模 5 s 心跳可取消）
- 不弹二次确认框（除卸载这类破坏性操作）。

---

## 五、开发标注规范

### 5.1 代码注释
- 修复类改动必须写 **日期 + 现象 + 根因 + 修法**（例如：
  `2026-12-07：gh-proxy 对 api 返回 403，直连偶发 DNS 失败 → 改用 releases/latest 重定向兜底`）；
- 不写“优化性能”这类空话，要写**实测数字**；
- 中英混排时，注释用中文，标识符用英文。

### 5.2 状态字段
- 新增 state 字段必须**同时**加进 `project_manager.save_project` 与 `load_project` 白名单；
- 新增 phase 必须同步 `_buttons_for_phase`（否则按钮全隐藏）。

### 5.3 UI 组件
- 每个组件必须有 `elem_id`（Agent 靠它识别按钮）；
- `_update_ui` 返回值个数必须与 `ui_outputs` 一致（漂移不报错，只串位置）；
- 新增组件后必须跑 `import app; app.build()`。

### 5.4 下载与网络
- 所有外网地址必须走 `backend/download_sources.py`（禁止散落硬编码）；
- 下载用 `backend/parallel_download.py`（默认 8 分片）；
- 多源必须**按实测速度排序**，并保留至少 3 个回退。

### 5.5 发版
- 版本号 `VERSION` + `CHANGELOG.md` 同步；
- tag 可能被占用（`git tag -l` 先查），占用则递增；
- 发版说明必须写**实测数字**与**已知问题**。

---

## 六、文档地图

| 文档 | 内容 |
|---|---|
`docs/ARCHITECTURE.md` | 模块结构 |
`docs/BACKENDS.md` | direct / ComfyUI 后端 |
`docs/MODELS.md`、`docs/MODEL-BENCH.md` | 模型与实测基准 |
`docs/AGENT-CHANNEL.md` | Agent 通道 |
`docs/CONFIG.md` | 配置项 |
`docs/INSTALL-FROM-SCRATCH.md` | 全新安装流程 |
`docs/NETWORK-AND-ENV.md` | 网络与镜像 |
`CHANGELOG.md` | 逐版本变更 |

# 铸想 ForgeForm · 架构检查（2026-11-30）

> 目的：不是夸结构，而是拿数据找出"下次会从哪里坏掉"。
> 所有数字由脚本扫描得出（281 个源码 .py，不含 tests/scripts/docs 之外的依赖包）。

## 一、规模与分层

```
源码 60,049 行 / 281 个 Python 文件
  backend   25,577 行   ← 业务与后端适配（最大头）
  tools     17,954 行   ← 安装/引导/权重/体检（部署相关）
  tests      6,131 行
  scripts    5,181 行
  ui         1,062 行   ← 本次拆出来的界面层
  app.py     1,459 行   ← 接线 + 启动
  boot         446 行   ← 一键安装器
```

最大的 6 个文件：

| 行数 | 文件 | 评价 |
|---|---|---|
| 2,113 | `backend/conversation.py` | 对话状态机 + 生成编排混在一起，仍是最大耦合点 |
| 1,880 | `backend/describer.py` | LLM 描述/扩写 + 多 provider，可再拆 |
| 1,738 | `backend/comfy_client.py` | 工作流构造，天然大 |
| 1,647 | `backend/pipeline.py` | 阶段编排，偏胖 |
| 1,459 | `app.py` | 已从 2,076 降下来，仍含启动/路由/后台任务 |
| 1,062 | `ui/`（7 个文件） | 本次新拆：layout / pure / sidebar / handlers_* |

## 二、依赖方向（跨层 import 次数）

```
tools    -> backend   107     ✅ 工具层调业务，正常
app      -> backend    32     ✅
ui       -> backend    15     ✅（UI 只用后端接口）
app      -> ui          6     ✅
backend  -> tools       3     ⚠️ 反向依赖，业务层不该依赖安装脚本
```

那 3 处 `backend -> tools` 需要处理：要么把被依赖的函数下沉到 `backend/`，
要么改成「运行时再 import + 明确失败提示」。这是下一轮要清的架构债。

## 三、配置耦合

**54 个文件直接读 `config.json`**，最多的：

```
tools/doctor.py 11 处 · backend/conversation.py 10 处 · backend/describer.py 9 处
tools/bootstrap_models.py 9 处 · backend/studio.py 8 处 · app.py 6 处
```

问题不是"读配置"，而是**没有单一入口**：改一个字段名要全文搜索，且每处都可能
按自己的默认值兜底（今天 3D 落到 ComfyUI 400 就是这么来的 ——
`stages.3d.default_model` 指向没装的模型，各处各自处理）。

今天加的 `backend/config_heal.py` 是第一步（启动时统一校正），
下一步应做 `backend/config.py`：一层 `get(key, default)` + schema 校验。

## 四、错误处理与日志

```
裸 except: 0                              ✅
except Exception: pass: 188 处            ⚠️ 太多静默
print 语句: 887 处                        ⚠️ 没有日志级别
TODO/FIXME/XXX: 2                         ✅
模块级可变常量（大写 dict/list）: 107      ⚠️ 隐式全局状态
```

188 处静默吞异常里，一部分是**故意的**（可选能力探测），但缺少"吞之前记一笔"的约定。
今天 `/healthz` 里能看到模型状态，但**运行时异常不落结构化日志** —— 这是部署排障的最大短板。

## 五、今天验证出的真实故障链（架构层面）

| 现象 | 根因 | 已修 |
|---|---|---|
| 生成完成但没有预览、没有建模按钮 | 默认出图模型 `qwen21_ref` 权重没装 → ComfyUI 400 → 静默失败 | `model_policy` 自动换可用模型 |
| 3D 建模必失败（400 /prompt） | `stages.3d.default_model=hunyuan21` 权重没装 → 落到 ComfyUI 3D 节点 | `config_heal` 启动自愈 |
| 重启后永久卡"正在 3D 建模" | phase 停在 generating/3d，无任务却无恢复 | `state_recovery` 回退 |
| 覆盖安装后仍是旧代码 | 解压出 `forgeform-vX/` 子目录，根目录没变 | 安装器合并覆盖 |
| 批量删函数误删 7 个 | 按行区间整体删除 | 改按 AST 逐个搬 + 函数清单比对 |

这五条有一个共同点：**单元测试全绿也发现不了**。现在补了三道网：

1. `pytest` 契约测试（14 个 UI 输出的元数/顺序）
2. `tools/verify.py` 152 项结构断言
3. `tools/ui_smoke_cdp.py` 真浏览器点一遍：出图 → 预览 → 建模 → STL

## 六、本次新增的部署能力

| 新增 | 作用 |
|---|---|
| `GET /healthz` | 一次说清：版本、ComfyUI 是否在线、模型装了几个、GPU、磁盘、problems |
| `tools/deploy_check.py` | 同一份数据的 CLI：`--json` 可接监控；退出码 0/1 可直接当部署门禁 |
| `desktop.py` 用 `-u` 启动 | 日志不再缓冲（之前排查 3D 失败时，服务端日志滞后十几分钟） |

实测：

```
铸想 ForgeForm · 部署体检  (v3.22.0)
  GPU        Tesla PG500-216 1271 MiB / 32768 MiB
  磁盘       369.0 GB 可用
  ComfyUI    在线  http://127.0.0.1:8188
  出图模型   3/7 已装  [z_image, flux_schnell, sdxl]
  3D 权重    2/6 已装  [hunyuan_mini, hunyuan2]
  一切正常 ✓
```

## 七、下一轮优先级（按风险排序）

1. **`backend/config.py` 单一配置入口**（消掉 54 处裸读，加 schema 校验）
2. **清掉 3 处 `backend -> tools` 反向依赖**
3. **结构化日志**：统一 `logging` + 文件轮转，`print` 逐步替换；静默 except 至少 `log.debug`
4. **单实例保护**：同目录重复启动时复用/提示，不再起第二个实例抢 GPU
5. **`conversation.py` 拆分**：把"生成编排"与"对话状态机"分开（2,113 行 → 目标 <1,200）

## 八、结论

- 结构方向是对的：`ui / backend / tools / boot` 四层清楚，依赖基本单向
- 主要风险**不在代码量**，而在"配置散、异常静默、缺运行时可观测性"
- 今天补的 `/healthz` + `deploy_check` + 配置自愈，正是把"部署靠猜"变成"部署可查"

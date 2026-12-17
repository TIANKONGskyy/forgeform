# 一键下载提速（v5.19.1）

> **v5.20.0/5.21.0 追加：模型下载**。见文末「模型下载」。

目标：一键安装的下载阶段不要再让用户等 1 分钟。

## 瓶颈定位（2026-12-17 实测）

- 旧一键路径：`install()` 先用 **tar 流式单连接**（49.5MB）→ 站点/Gitee；实测最终落到 Gitee tar：
  **47.2MB @ ~2.0MB/s，下载+解压 52.4s**（`boot-before`，`FF_CONNS=8` 但流式不走多连接）。
- 主包 zip 22.7MB 里，**~20MB 是 `ui/perform/mp`**：MediaPipe hand/face + WASM（原始 35MB）：
  `vision_wasm_internal.wasm` 12.4MB、`vision_wasm_nosimd_internal.wasm` 11.6MB、`hand_landmarker.task` 7.46MB、
  `face_landmarker.task` 3.58MB。只服务「动作工坊」手势/面部追踪，安装阶段用不到。
- 站点 `zykt.space` 走 CF 隧道：探针快，但整包单连接会卡尾（22.7MB 8 连接卡在 16.3MB；5.7MB 单连接 32s）。
- 多连接 Range 对 Gitee/gh-proxy/GitHub 也不稳定：8 连接会卡在 9–16MB；单连接反而能跑完（~1.7–1.9MB/s）。

## 方案

1. **主包瘦身**：`ui/perform/mp` 拆成独立 `forgeform-motion-v<tag>.zip`（16.9MB）；主包只带核心代码。
   - 实测：主包 zip **22.7MB → 5.7MB**；tar 49.5MB → 12.7MB。
2. **下载路径**：zip 优先、**单连接**（避开多连接卡尾）；镜像顺序 **Gitee → gh-proxy → 站点 → GitHub**；
   SHA256（站点清单）+ zip CRC 双校验；tar 流式仅作兜底。
3. **动作素材按需**：首次在「动作工坊」点追踪时，`stage.js` 调 `GET /api/motion/status` 检查；
   缺失则 `POST /api/motion/ensure`（Studio token）下载 16.9MB 素材包、校验 SHA、解压到 `ui/perform/mp`；
   已安装用户目录里已有 `mp` 则直接可用。
4. **站点/Gitee/GitHub**：`forgeform-latest.json` 增加 `motion_pack`；Gitee/GitHub release 上传 motion 包；
   老用户升级保留原 `ui/perform/mp`。

## 结果

| 阶段 | 旧 | 新 |
|---|---|---|
| 主包下载 | 47.2MB 单连接流式 tar，**52.4s**（`boot-before`） | 5.7MB zip，单连接（见实测） |
| 动作素材 | 含在主包里，每次下载 | 0（首次动作追踪时另下 16.9MB） |
| 校验 | 仅字节数 | SHA256 + zip CRC |
| 镜像 | 站点优先（卡尾） | Gitee/gh-proxy 优先，站点兜底 |

实测（v5.19.1 最终包）：
- 一键主包下载：见 `outputs/audit/2026-12-17/RELEASE-5.19.1.md` 实测；实测 **9.7s**（下载 7s + 解压 2s，Gitee 5.5MB zip）。
- 首次动作追踪素材下载：约 17MB（Gitee ~10s），之后本地直接加载。
- 旧路径基线 52.4s；新主包 5.7MB。

## 文件

- `boot/ff_boot.py`：`_install_fast`（zip/单连接/SHA+CRC/镜像顺序）、`_manifest_asset`、`_head_many`、`_rank_sources`。
- `backend/motion_pack.py`：动作素材按需下载/校验/解压；`GET /api/motion/status`、`POST /api/motion/ensure`。
- `ui/perform/stage.js`：追踪前自动 ensure 素材。
- `tests/test_boot_fast_download.py`、`tests/test_motion_pack.py`。
- 构建脚本（不在仓库）：排除 `ui/perform/mp` 与 `.gitattributes` 的 `export-ignore`（docs 宣传素材/样例模型），
  生成精简 zip/tar + `forgeform-motion-<tag>.zip`。

## 模型下载（5.20.0 / 5.21.0）

**5.21.0 第三主机 Gitee hf-models**：`tencent/Hunyuan3D-2mini` → `hf-models/Hunyuan3D-2mini`（`raw/main`），
Gitee LFS 实测 **4.72MB/s**（408MB 用 87s；不支持 Range，单连接）；Hunyuan 2.1 同映射；FLUX.2 的 Gitee 镜像
仅 0.01–0.19MB/s，不启用。`fetch_model` 对 `gt:` 源按已知实测优先；`auto` 现在按文件在 HF / ModelScope / Gitee 三主机间分流。
三主机合计：HF 3.22 + MS 3.06 + Gitee 4.72 ≈ **11MB/s**；19GB 模型预计 **~30–40min**（样本折算，未整包实跑）。

### 实测瓶颈

| 源/方式 | 160MB 样本实测 |
|---|---:|
| HF 直连 4 线程（旧 `fetch_bundle --threads 4`） | 2.16 MB/s |
| HF 直连 8 线程 | 2.51 MB/s |
| HF 直连 16 线程 | **3.22 MB/s** |
| ModelScope 单连接 | 0.98 MB/s |
| ModelScope 4 线程 | **3.06 MB/s** |
| ModelScope 8/16 线程 | 8 连接起卡（0.95 / 0.06 MB/s） |
| `hf-mirror.com` | 已 308 跳转到 huggingface.co；`hf-api.gitee.com` 502 |
| HF+MS 并发（160+408MB） | **3.54 MB/s**（小样本，含串行尾巴） |

结论：单站被限速 ~3MB/s；**把不同文件分到 HF 与 ModelScope 两个主机**才是有效提速，盲目加连接会卡。

### 改动

- `tools/fetch_model.py`：新增 `MS_REPOS`（FLUX.2 Klein 4B、Hunyuan3D-2mini/2.1）与 `_source_url`；
  MS 用 `master` + 4 线程上限；文件清单仍走 HF；`X-Linked-Etag` 绑定分片（MS HEAD 无 ETag）；
  同一仓库多个大文件由 `fetch_model` 交替起点（第 1 个 MS、第 2 个 HF…）。
- `tools/fetch_bundle.py`：支持 per-item `--mirror`；线程上限 4→16。
- `backend/studio.py`：模型清单中第一个 MS 可用仓库走 `auto`，其余 `hf`；`workers=2 / file_workers=2 / threads=8`。
- 已装模型仍跳过；`pydeps` 走 PyTorch 官方 53MB/s 级镜像；`xingshu` 1.27GB 单连接 1.36MB/s 未改（只 minimal/starter 用）。

### 预期（未整包 19GB 实跑）

| 方案 | 模型 19GB（FLUX 15GB + 2mini 4GB） |
|---|---|
| 旧：HF 4 线程（~2.2MB/s） | ~2.4h（加 pydeps/解压更久） |
| 新：HF+MS 分流（~5MB/s 并发） | **~40–60min** |

实跑证据：160MB MS 3.06MB/s（53s）；HF 16 线程 3.22MB/s（50s）；569MB HF+MS 并发 3.54MB/s（161s）；
`fetch_bundle` 2 仓库并发正常；`_identity` 对 MS `X-Linked-Etag` 生效（否则会退化为单连接）。

# 表情包套图（P1，v5.30.0）

> 入口：旧「创作空间」→ 模板 · 一键同款 → **🎁 表情包套图**；或对话 `把当前参考图做成一套表情包`；
> 或「一键处理当前模型 → 做一套表情包（当前参考图）」。参考图 → 6 张透明 PNG + 6 个弹跳 GIF + 拼图 + ZIP。
> 纯 CPU 合成（抠图走本机 BiRefNet ~3s）；不依赖新模型/云/人脸捕捉。

## 产物

| 文件 | 说明 |
|---|---|
| `sticker_01_收到.png` … `sticker_06_加油.png` | 512×512 透明底；主体白色描边 14px + 底部描边文字（黑字白边，微软雅黑粗体） |
| `sticker_01_收到.gif` … | 512×512 白底弹跳（12 帧 / 80ms / 循环） |
| `sheet.png` | 3×2 拼图预览（深色底 + 白卡） |
| `preview_white.png` | 白底首图；作为当前参考图/可继续生成 3D |
| `README.txt` | 文字/文件/用法 |
| `stickers_<时间>.zip` | 全部打包；登记进「我的资产」（新类型：表情包 😀） |

- 文字：模板「提示词」栏填表情文字，逗号/顿号/换行分隔，最多 8 个；留空 = 默认 `收到，好的，谢谢，震惊，无语，加油`。
- 结果同时进当前项目 `stickers/<时间>/`、候选/参考图（白底首图）、对话（拼图）、「我的资产」。

## 实测（2026-12-18）

- 真机 `make_pack`：参考图 1024² → 6 PNG（~199KB/张）+ 6 GIF（~349KB/个）+ sheet + ZIP；**14.1s**（抠图 3.13s + 合成/GIF 量化）。
- 真浏览器（开发 7875，Edge/CDP，512 参考图）：对话 `把当前参考图做成一套表情包` → **10.19s**（抠图 3.17s），
  6 PNG + 6 GIF + ZIP 3.23MB + 资产号 `2a9b57af289c`；截图 `p0a-shots/140-143`（拼图/对话/GIF/ZIP）。
- 单测 `tests/test_sticker_pack.py` 4 条（文字解析、PNG/GIF/ZIP、默认/无 GIF、对话 handler）+ 模板注册表更新；全量见发布记录。
- 说明：6 张图共用同一张参考图表情，仅文字不同（2.5D 表情变化/52 blendshape 面捕留后续）；GIF 为白底弹跳（PNG 透明底供贴纸）。

## 实现

- `backend/sticker_pack.py`：`parse_captions`、`_compose`（贴纸 + 文字）、`_gif_frames`（弹跳 12 帧）、`_sheet`（拼图）、`make_pack`（PNG/GIF/README/ZIP）。
- `backend/templates.py`：第 6 个模板 `sticker_pack`（图标 🎁，提示词=captions）；`app.py`：模板分支 + `_run_sticker_pack_chat`（对话/一键分流）；
  `backend/capability_router.py`：表情包/贴纸包/表情贴纸/表情套图 → `sticker_pack`；`ui/layout.py`：一键 14 项；资产新类型 `sticker`。
- 未改旧 UI 布局；模板下拉自动 6 项。

## 边界

- 2D 文字表情包；所有文字共用同一张图（不做表情/姿态变化）；2.5D/52 blendshape 面捕 + WebAR 留 P1 余下。
- GIF 白底（透明 GIF 调色板/边缘未做）；PNG 透明底；字体用系统微软雅黑/黑体，无字体时回退默认（中文可能缺字）。
- 抠图失败/参考图缺失会明确报错；切图只做主体+文字，不做多主体。
- 6GB：抠图约 4.6GB，合成纯 CPU；未在 6GB 实机验证。

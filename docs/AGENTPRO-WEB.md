# Agent Pro 网站模板插件

## 已安装

文件：

```text
%LOCALAPPDATA%\ZYKT Agent Pro\plugins\web_templates.py
```

已签名（`plugins.trust.json`），Agent Pro 工具列表里会出现：

```text
plugin_web_templates_make_website
```

## 540 套映射

```text
6 themes × 10 palettes × 9 fonts = 540
```

- `themes`: tech / editorial / minimal / warm / brutalist / glass
- `palettes`: 深色、浅色、紫、橙、粉、青、靛、绿、洋红等
- `fonts`: 系统无衬线 / 衬线 / 等宽 / 黑体 / 宋体等

`template` 传 `tpl-001` … `tpl-540`；不传则按标题哈希稳定选一套。

## 模型自写模板

工具也接受：

```json
{"custom_html": "<!doctype html>…", "custom_css": "…"}
```

模型可以直接写整页 HTML/CSS，插件只落盘；超 500 KB 拒绝。

## 强模型建议

Agent Pro `models.json` 新增：

| 模型 | 显存 | 用途 |
|---|---:|---|
| Qwen3.5-9B Q4 | ≥8 GB | 文案/规划/网页结构 |
| Qwen2.5-Coder-7B Q4 | ≥8 GB | HTML/CSS/JS 模板 |
| Qwen3.5-4B Q4 | 4.33 GB | 6 GB 笔记本可用 |

6 GB 笔记本不要跑 9B；用 4B 生成内容 + 540 模板渲染，或 7B Coder 只写模板。

## 实测

Agent Pro 4B 通过工具调用生成：

```text
template=42 / theme=glass
6.2 s
C:\Users\mac\ZYKT-Workspace\websites\AgentPro-测试-232136\index.html
```

## 安装/重签

```powershell
Copy-Item tools\agentpro_web_templates.py "$env:LOCALAPPDATA\ZYKT Agent Pro\plugins\web_templates.py" -Force
cd D:\myagent\windows_pro
python -c "import runtime_ext; print(runtime_ext.sign_plugin('web_templates'))"
```

Agent Pro 无需重启即可在 `/api/runtime/tools` 看到新工具；模型下一轮计划会带上它。

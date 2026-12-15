# 铸想专用 Agent 能力

本地 Agent 可以直接调用，不需要外接 Agent Pro：

| 工具 | 作用 |
|---|---|
| `forgeform_status` | 版本、7860/7862/8188/8090 端口、星枢模型、磁盘 |
| `forgeform_outputs` | 读取图片 / 3D / STL / PPT / Word / Excel / 网站产物 |
| `forgeform_doctor` | 环境体检 |
| `forgeform_update` | 检查更新；`action=update, confirm=true` 才真正更新 |
| `forgeform_verify` | 产品校验 |
| `forgeform_config` | 读/改 config（密钥字段拒绝） |
| `forgeform_download` | 下载一键安装器到 `outputs/downloads`（不执行） |

这些工具走 `backend/forgeform_ops.py`，实际操作 `tools/forgeform_agent.py`
的固定命令；Agent 不能传任意 shell。

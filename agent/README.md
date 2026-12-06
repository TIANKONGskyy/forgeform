# 本机 Agent 协作

本机 Agent 使用本机铸想。MCP 入口为 `tools/forgeform_mcp.py`；它只连接回环地址，使用本机 Agent 授权，不把密钥写入命令参数。可通过 `FORGEFORM_PORT` 选择实例，或者用 `FORGEFORM_AGENT_TOKEN` 在环境变量中提供本机授权。

1. 启动铸想后，使用 `forgeform_claim` 连接实例。
2. 使用 `forgeform_sessions` 选择活动界面会话和作品；将两者的标识传给 `forgeform_choices` 和 `forgeform_state`，用 `forgeform_activity` 查看用户操作与结果。
3. 使用 `forgeform_choose` 选择当前可用的一项。先进入区域，展开二级菜单并等待实际确认，再选择其中的按钮；若返回 `command_id`，通过 `forgeform_command_status` 等待真实回执并重新读取选项。
4. 结束时使用 `forgeform_release`。

工具及教程根据注册表生成，但某些区域或动作可能尚未接入界面；运行时的可用状态和真实回执为准。不得通过内部调用绕过界面分层。不要把高亮、排队或者请求成功等同于任务完成。人正在输入时保护草稿；作品生成后检查实际产物。

从项目根目录运行 `python tools/gen_agent_skills.py --check` 检查生成内容是否与注册表一致。

# -*- coding: utf-8 -*-
"""Agent 规划的 JSON Schema：把「自由文本 + 事后解析」换成「语法约束解码」（2026-12-02）。

为什么
------
以前：prompt 里写"只输出 JSON"，模型偶尔带思考/围栏/少括号 →
`json.loads` 失败 → 重试一次 → 再失败就回退关键词（用户感觉"变笨"）。
日志里 `[agent] 第 1 次 JSON 解析失败，重试` 就是这么来的。

现在：把这个 schema 直接交给推理端做**约束解码**
- Ollama：`format: <schema>`
- OpenAI 兼容（Strata / remote）：`response_format={"type":"json_schema", ...}`
- 不支持时自动退回 `{"type":"json_object"}`，行为不变

计划结构（与 `_finalize_plan` 读取的字段一致）：
    understanding: [str]   这一步理解到了什么（给用户看的过程）
    reply:         str     给用户的回复
    actions:       [{name, args}]  要执行的动作
"""
from __future__ import annotations

from typing import Final

# 动作名允许的值（与 agent 的执行器对齐；新增动作时同步这里）
ACTION_NAMES: Final[tuple[str, ...]] = (
    "answer",            # 只回话，不动工作流
    "set_param",         # 改参数（尺寸/颜色/材质…）
    "set_requirement",   # 写入/更新需求
    "generate_image",    # 生成图片
    "enhance_image",     # 高清重绘
    "modify_image",      # 改图（重绘/调色）
    "generate_3d",       # 建模
    "export_stl",        # 导出 STL
    "open_bambu",        # 打开 Bambu Studio
    "new_conversation",  # 新建对话
    "switch_conversation",  # 切换历史对话
    "make_pptx",
    "make_docx",
    "make_xlsx",
    "make_website",
    "rig_model",
    "paint_model",
    "forgeform_status",
    "forgeform_outputs",
    "forgeform_doctor",
    "forgeform_update",
    "forgeform_verify",
    "forgeform_config",
    "forgeform_download",
    "local_status",
    "pc_list",
    "pc_read",
    "pc_write",
    "pc_patch",
    "pc_mkdir",
    "pc_apps",
    "pc_screenshot",
    "run_shell",
    "web_fetch",
    "web_search",
    "read_docx",
    "read_pptx",
    "read_xlsx",
    "read_pdf",
    "memory_add",
    "memory_search",
    "skill_list",
    "skill_read",
    "gaussian_rebuild",
    "gaussian_list",
)

PLAN_SCHEMA: Final[dict] = {
    "type": "object",
    "properties": {
        "understanding": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 6,
        },
        "reply": {"type": "string", "maxLength": 2000},
        "actions": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "enum": list(ACTION_NAMES)},
                    "args": {"type": "object"},
                },
                "required": ["name"],
            },
        },
    },
    "required": ["reply", "actions"],
}


def schema_for(model_name: str = "plan") -> dict:
    """OpenAI 风格包装（response_format 用）。"""
    return {"name": model_name, "schema": PLAN_SCHEMA, "strict": False}

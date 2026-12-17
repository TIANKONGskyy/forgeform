"""工作流专家 agent：把用户的话翻译成对工作流的**动作**，而不是只回话（2026-09-22）

问题背景
    原架构是「关键词分类器(intent_classifier) + 固定状态机(conversation)」：
    `if "换成" in text` / `if "小一点" in text` …。这条路注定一直打补丁——
    说「颜色换蓝的」能过，说「那个蓝不够正，弄正一点」就漏了。而模型明明懂。

现在
    LLM（常驻对话模型）读「用户这句话 + 当前工作流状态 + 最近几轮对话」，
    输出**严格 JSON**：
        {"understanding": ["…"], "reply": "…", "actions": [{"name": "...", "args": {...}}]}
    后端只做三件事：白名单校验 → 参数归一化/夹取 → 按序调用现有执行器。
    LLM 不可用 / JSON 解析失败 → plan() 返回 None，上层回退原关键词路径（永不断流）。

设计原则
    · 决策权交给模型，执行权留在后端（模型不能凭空造出一个新动作）
    · 所有参数都要过 validate：尺寸夹取、模型名必须在 config 里、分辨率必须是
      get_resolutions() 的真实 key（这几处历史上都出过静默回退的坑）
    · 纯问答也必须能用（answer 动作 = 不动作，只回话）
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path
from typing import Optional

from . import describer
from . import local_tools
from . import gs_tools
from .plan_schema import PLAN_SCHEMA

ROOT = Path(__file__).parent.parent

# ── 动作白名单：name → (说明, 参数说明) ────────────────────────────────
# 说明会直接进 LLM 的 prompt，所以要写得让模型能正确选择。
TOOLS: dict[str, dict] = {
    "set_requirement": {
        "desc": "记录/追加用户对要做的物体的需求描述（累积，不覆盖）。首轮和后续补充都用它。",
        "args": {"text": "str，用户这次表达的需求原话（可稍作规整，但不要漏信息）"},
    },
    "set_param": {
        "desc": "直接设置生成参数（用户明确要改某项参数时用，例如'换成蓝色''做成 90 毫米'）",
        "args": {
            "color": "str，如 蓝色/哑光黑（可选）",
            "size_mm": "number，成品打印尺寸毫米，20~300（可选）",
            "style": "str，写实/卡通/工业设计 等（可选）",
            "model": "str，生图模型 key（可选，非必要不要改）",
            "resolution": "str，必须是 512×512 (快速)/1024×1024 (正方形) 等档位名（可选）",
        },
    },
    "generate_image": {
        "desc": "按当前需求生成图片（两阶段：先 512 快速预览）",
        "args": {},
    },
    "enhance_image": {
        "desc": "把当前选中的预览图 img2img 高清重绘到 1024（生成建模前会自动做）",
        "args": {},
    },
    "modify_image": {
        "desc": "按用户的新要求**重新生成**图片（用户对当前图不满意、要改颜色/形状/细节时用）",
        "args": {"note": "str，一句话说明这次要改什么"},
    },
    "generate_3d": {
        "desc": "用当前选中的图片做 3D 建模（会自动先高清重绘，并导出 STL）",
        "args": {
            "model": "str，3D 模型 key（可选，默认 hunyuan21 = Hunyuan3D 2.1）",
            "quality": "str，标准/高（可选）",
        },
    },
    "export_stl": {
        "desc": "导出/重新导出可打印 STL（可指定尺寸与优化档）",
        "args": {
            "size_mm": "number，20~300（可选）",
            "preset": "str，print_ready 等（可选）",
        },
    },
    "rig_model": {
        "desc": "给当前 3D 模型绑骨骼（纯 Python 模板骨，输出带 skin 的 GLB）",
        "args": {"tier": "template（默认）或 riganything",
                 "template": "auto/humanoid/quadruped/axis"},
    },
    "paint_model": {
        "desc": "给当前 3D 模型贴图（纯 Python 三平面投影 + UV，输出带贴图 GLB）",
        "args": {"quality": "纯 Python 投影（默认）"},
    },
    "make_pptx": {
        "desc": "生成 PPT 文件；需要标题和每页要点，输出 .pptx 路径",
        "args": {"title": "str", "subtitle": "str（可选）",
                 "slides": "list[{title, bullets:[str], notes}]"},
    },
    "make_docx": {
        "desc": "生成 Word 文档；输出 .docx 路径",
        "args": {"title": "str", "paragraphs": "list[str] 或 [{heading, paragraphs}]"},
    },
    "make_xlsx": {
        "desc": "生成 Excel 表格；输出 .xlsx 路径",
        "args": {"title": "str", "sheets": "list[{name, rows:[[..]]}]"},
    },
    "make_website": {
        "desc": "生成静态网站（index.html + style.css）；输出目录/首页路径",
        "args": {"title": "str", "tagline": "str（可选）",
                 "sections": "list[{heading, body, items}]"},
    },
    "forgeform_status": {
        "desc": "查看铸想本机状态：版本、7860/7862/8188/8090 端口、星枢模型、磁盘余量",
        "args": {},
    },
    "forgeform_outputs": {
        "desc": "读取铸想本机产物列表（图片/3D/STL/PPT/Word/Excel/网站），返回路径和大小",
        "args": {"kind": "image/model/office/website/all（可选）", "limit": "int（可选，默认20）"},
    },
    "forgeform_doctor": {
        "desc": "给铸想做环境体检（Python/GPU/ComfyUI/权重/端口）",
        "args": {},
    },
    "forgeform_update": {
        "desc": "检查铸想更新；action=update 且 confirm=true 才真正更新",
        "args": {"action": "check/update", "confirm": "bool"},
    },
    "forgeform_verify": {
        "desc": "跑铸想产品守卫（默认快速）",
        "args": {"fast": "bool（默认 true）"},
    },
    "forgeform_config": {
        "desc": "读取/修改 config.json（密钥字段拒绝写入与回显）",
        "args": {"action": "get/set", "key": "a.b", "value": "str"},
    },
    "forgeform_download": {
        "desc": "下载铸想一键安装器到 outputs/downloads（只下载，不执行）",
        "args": {"what": "setup"},
    },
    "new_conversation": {"desc": "新建对话组（开始做下一个东西）", "args": {}},
    "switch_conversation": {
        "desc": "切换到历史对话组",
        "args": {"folder": "str，对话组文件夹名"},
    },
    "open_bambu": {"desc": "把当前 STL 交给 Bambu Studio / 发打印", "args": {}},
    "answer": {
        "desc": "只回应用户（闲聊、提问、给建议），不做任何工作流动作",
        "args": {},
    },
}
# Built-in local enhancements (PC/files/apps/screenshot/web/office-read/
# memory/skills/opt-in shell) share the same whitelist and execution loop.
TOOLS.update(local_tools.TOOLS)
TOOLS.update(gs_tools.TOOLS)


_RICH_ACTS = {"set_requirement", "set_param", "modify_image", "answer"}
_RICH_MIN = 140


def _param_line(state: dict, actions: list) -> str:
    """把「即将生效」的参数拼成一行。

    注意要用 actions 里的 set_param 覆盖一遍 —— plan() 在**执行前**做后处理，
    直接读 state 会显示旧值（比如用户刚说"改成黑色"却显示"蓝色"）。
    """
    p = dict(state.get("auto_params") or {})
    for a in actions:
        if a["name"] == "set_param":
            p.update({k: v for k, v in (a["args"] or {}).items() if v})
    size = p.get("size_mm") or state.get("stl_size")
    size_txt = f"{size:g}mm" if isinstance(size, (int, float)) else "待定"
    return (f"风格 {p.get('style') or '待定'} ｜ 尺寸 {size_txt} ｜ "
            f"颜色 {p.get('color') or '待定'}")


def _ensure_rich(reply: str, state: dict, actions: list, user_text: str = "") -> str:
    """Do not invent requirements or append unrelated boilerplate to short replies."""
    return reply


_QUESTION_HINTS = ("吗", "呢", "?", "？", "还是", "怎么", "如何", "为什么", "哪个", "能不能",
                   "可不可以", "好不好", "建议", "推荐")
# 命令句判据：又短 + 含动作动词。需求描述则是成句的补充说明（"再加个防滑纹，表面别太亮"）。
# 不用纯关键词白名单——那样永远列不全（"出一版图看看"就不含字面的"出图"）。
_CMD_VERBS = ("出", "生成", "建模", "打印", "导出", "开始", "重新", "重做", "换", "满意",
              "好了", "可以了", "下一个")
_CMD_MAX_LEN = 14
_REQ_PHASES = ("empty", "confirm", "refining", "selecting")
# 产出型动作：模型有时不先记需求、直接安排出图/建模，执行层会以
# "用户没明确要生成"把这一步挡回去（见 conversation._execute_plan）。
# 这种回合也要先把需求记下来，否则回复说"需求已记录"、状态里却是空的。
_GEN_HINTS = ("生成图片", "出图", "生图", "画一张", "生成一张", "改图", "修改图片",
              "建模", "生成模型", "开始建", "做3D", "3D建模", "生成3D")
_GEN_ACTIONS = {"generate_image", "generate_3d", "modify_image", "enhance_image"}
_GREETINGS = {"你好", "您好", "hi", "hello", "嗨", "在吗", "在不在", "谢谢", "多谢",
              "好的", "好", "嗯", "ok", "okay", "收到", "辛苦了", "早上好", "晚上好"}
# 2-5 个字的短句里，「随便/都行/算了」这类不是需求，记进 state 只会污染提示词
_SHORT_NOISE = ("随便", "都行", "你定", "你看着办", "看着办", "不知道", "不确定",
                "算了", "不用", "没事", "再见", "等等", "等下")


def _is_greeting(text: str) -> bool:
    return (text or "").strip().lower().rstrip("!！。.,，~～ ") in _GREETINGS


def looks_like_question(text: str) -> bool:
    t = (text or "").strip()
    return any(h in t for h in _QUESTION_HINTS)


def looks_like_command(text: str) -> bool:
    """短句 + 动作动词 = 命令（别当成需求记，否则 prompt 里会混进"出一版图看看"）"""
    t = (text or "").strip()
    return len(t) <= _CMD_MAX_LEN and any(h in t for h in _CMD_VERBS)


def guard_requirement_recorded(state: dict, user_text: str, actions: list) -> list:
    """需求阶段里"只回话、不动手"的回合，必须把用户这句**记进需求**。

    实测（同一句话跑两次）：'再加个防滑纹，表面别太亮' 有时返回 set_requirement+answer，
    有时只返回 answer —— 后者会把用户刚说的细节**静默丢掉**（下次出图提示词里没有防滑纹）。
    所以除了 prompt，加一道确定性保护：需求/选图阶段的非提问、非命令陈述一律补 set_requirement。

    2026-09-22：selecting（已出图）也纳入 —— "看完图再补细节"是最常见的动作，
    但那时的 phase 是 selecting，原先不覆盖。
    """
    if (state or {}).get("phase") not in _REQ_PHASES:
        return actions
    names = {a.get("name") for a in actions}
    text = (user_text or "").strip()
    # 2026-12-08：以前只要模型给了别的动作就完全不管，于是
    #   「魔法书」→ 模型直接排 generate_3d（没记需求）→ 执行层以"用户没明确要生成"
    #   把建模挡回去 → 状态还是空的，用户看到"只聊天、不出图"。
    # 现在：只排了产出型动作、而用户这句话里根本没有"生成/建模"字样时，也要补记需求。
    only_generate = bool(names) and names <= ({"answer"} | _GEN_ACTIONS)
    asks_generate = any(h in text for h in _GEN_HINTS)
    if (only_generate and asks_generate and "set_requirement" not in names
            and ("一张" in text or "一个" in text)):
        # 用户明确说“生成一张/一个…”，但模型只排了 answer 或直接排 generate_image；
        # 空需求时执行层会把生成挡回去，先把这句话记成需求。
        print(f"[agent] 生成句缺需求，自动补记: {text[:30]!r}")
        return [{"name": "set_requirement", "args": {"text": text}}] + list(actions)
    if names - {"answer"} and not (only_generate and not asks_generate):
        return actions
    if "set_requirement" in names:               # 模型自己记了，别重复
        return actions
    # 长度下限从 6 放宽到 2：用户常用**一个名词**当需求（"魔法书""猫咪""笔筒"），
    # 这些短句原先被直接跳过，等于把用户的话丢了。
    if len(text) < 2 or looks_like_question(text) or looks_like_command(text) or _is_greeting(text):
        return actions
    if len(text) <= 5 and any(w in text for w in _SHORT_NOISE):
        return actions
    print(f"[agent] 兜底记录需求（模型没记）: {text[:30]!r}")
    return [{"name": "set_requirement", "args": {"text": text}}] + list(actions)


# ── 跑题拦截（确定性兜底，2026-10-14）────────────────────────────────
# ★ 为什么除了 prompt 还要来一道：实测微调模型在"别跑题"这条上并不稳 ——
#   问它「写个 Python 快排」它照样会认真写出一段代码。那是纯烧算力还答错定位。
#   而跑题的特征词很集中，用一条硬规则挡住成本几乎为零，比任何 prompt 都可靠。
#   注意：只挡**明确**是别的活儿的请求；沾一点边的（问材料/尺寸/壁厚）一律放行，
#   宁可放过也别误伤真需求 —— 把用户的零件描述当成跑题是灾难。
_OFFTOPIC_PAT = re.compile(
    r"(写|编|来|帮我写|生成).{0,6}(代码|脚本|程序|函数|算法|正则|sql|html|css|python|java|c\+\+|bash)"
    r"|快排|冒泡|二分查找|递归|爬虫"
    # 「写一首诗」「写诗」——「首」在计数位和「诗」同为二字，故单列一条
    r"|写(一)?(篇|段|首|个)?.{0,12}?(作文|文章|文案|诗词|诗|词|小说|故事|邮件|简历|周报|总结|报告|文案)"
    r"|写(一)?首?诗"
    r"|翻译|translate"
    r"|解(一下)?(这个)?(方程|数学题)"
    # 纯算式：允许「1+1等于几」「3*4是多少」这种
    r"|\d+\s*[-+*/×÷]\s*\d+"
    r"|什么(是)?(历史|政治|地理|生物|化学)题?"
    r"|讲(个|一下)?(笑话|故事)|唱(首歌|歌)|陪我聊|聊聊天|无聊"
    r"|扮演|角色扮演|cosplay|假装你是"
    r"|今天(天气|股市|新闻)|股票|彩票|比特币"
    , re.I)

# 命中这些词 → 一定是本职需求，绝不当跑题（"写"字在新需求里很常见）
_ONTASK_PAT = re.compile(
    r"模型|建模|打印|零件|部件|外壳|支架|底座|盒子|容器|杯子|花瓶|手办|摆件|公仔"
    r"|尺寸|毫米|mm|壁厚|倒角|圆角|镂空|支撑|填充|材料|树脂|PLA|ABS|PETG|尼龙"
    r"|出图|生成图|预览图|渲染|STL|GLB|3D|三维|切片|Bambu|拓竹|喷头|层高"
    , re.I)


def looks_offtopic(text: str) -> bool:
    """这句话是不是跟「做出一个零件」无关的别的活儿。

    ★ 双向判据：命中跑题特征 **且** 不含任何本职关键词，才算跑题。
      单靠跑题特征词会误伤 —— 例如「帮我写个支架的建模参数」含"写"也含"支架"，
      这里因为「支架/建模」在本职词里，直接放行。
    """
    t = (text or "").strip()
    # ★ 下限设 2：像「写诗」「翻译」这种跑题请求本身就极短（4 字门限会把它们全放过去）。
    #   而误伤风险由 _ONTASK_PAT 兜着 —— 真需求词都至少 2 字，且跑题特征词很专。
    if len(t) < 2:
        return False
    if _ONTASK_PAT.search(t):
        return False
    return bool(_OFFTOPIC_PAT.search(t))


def guard_offtopic(state: dict, user_text: str, actions: list) -> list:
    """跑题时把动作**清零**，只留 answer —— 防止模型一边说"我不做这个"一边偷偷动手。

    只清「产出型」动作（生成/建模/导出），保留 answer 让模型把回绝的话说出来。
    这样即使模型判错、prompt 没拦住，也不会真的烧掉一次 GPU 生成。
    """
    if not looks_offtopic(user_text):
        return actions
    kept = [a for a in actions if a.get("name") in ("answer",)]
    dropped = [a.get("name") for a in actions if a.get("name") != "answer"]
    if dropped:
        print(f"[agent] 跑题拦截，已清掉动作 {dropped}: {user_text[:30]!r}")
    if not kept:
        kept = [{"name": "answer", "args": {}}]
    return kept


def _thinking_gist(text: str, limit: int = 300) -> str:
    """从模型的思考文本里抽出"结论段"，供 UI 展示它到底权衡了什么。

    思考的收尾部分才是它的判断依据（前面往往是复述需求），所以取尾部；
    再逐行去掉空行，压成一段。
    """
    t = (text or "").strip()
    if not t:
        return ""
    tail = t[-limit * 2:] if len(t) > limit else t
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    gist = " ".join(lines)
    return gist[-limit:] if len(gist) > limit else gist


# ── 精简 prompt（给**微调后**的模型用，2026-09-22）────────────────────
# 现在这份 5678 字的 _SYS 是把规则硬塞进 prompt。微调的意义就是让模型把规则**内化**，
# 推理时只需一句任务说明 + 状态 + 用户话（实测 v7 那条线就是这么做的）。
# 训练数据必须与这里**逐字一致**，否则微调白做（见 finetune/gen_agent_dataset.py）。
_COMPACT_SYS = """你是「铸想 ForgeForm」3D 打印工作流的专家 agent。读工作流状态和用户这句话，决定这一轮做什么。

你是 ZYKT studio 的铸想助手。只根据当前运行信息回答所用模型，信息不足时说不确定；
不要把其他设备的模型、硬件、隐私和网络配置当成本机事实。

基础动作（扩展动作同样可选）：
set_requirement{"text": 需求原文} ｜ set_param{"color","size_mm","style","model","resolution"} ｜
generate_image{} ｜ enhance_image{} ｜ modify_image{"note"} ｜ generate_3d{"model"} ｜
export_stl{"size_mm"} ｜ new_conversation{} ｜ switch_conversation{"folder"} ｜ open_bambu{} ｜ answer{}

关键规则：
1. 描述/补充需求 → set_requirement（累积）；明确改某项参数 → set_param
2. **不要抢跑生成**（生成要烧几十秒 GPU）：只有用户明确要看结果（"出一版""重新生成"）才 generate_image/modify_image；
   只是补细节 → set_requirement + answer，提示点「🎨 生成图片」
3. 含糊不满（"不太满意"）→ 只 answer 先问清要改哪里
4. 已有 3D 模型时只改尺寸/重导 STL → set_param + export_stl，**不要**重建模
5. 要打印但还没有 STL → generate_3d（会自动导 STL）再 open_bambu
6. 纯咨询/建议（问 3D 打印、建模、材料、尺寸、结构相关）→ answer，不动工作流
7. 换一个东西做 → new_conversation 再 set_requirement

8. 允许处理建模、打印、下列扩展动作及铸想自身问题。无关请求用 answer 简短说明范围。
9. 明确要求执行支持的任务时必须给出对应动作。状态查询、列出产物、体检分别调用 forgeform_status、forgeform_outputs、forgeform_doctor。制作 Excel 表用 make_xlsx。不要声称已经执行，等工具返回结果。
10. 不替用户确认更新、下载或更改设置。单纯询问如何操作只用 answer。
输出：只输出一个 JSON 对象，不要围栏、不要解释。
{"actions":[{"name":"动作名","args":{}}],"understanding":[],"reply":"简短中文答复"}

═══ reply 篇幅（★ 重要，别一律写长）═══
· 首次接触（这组还没有需求 / 用户刚说第一句）→ 60-100 字，硬上限 120 字。
  简短确认用户真正提出的需求；未指定的尺寸、颜色、材质不要当作已决定。
  绝对不要列参数清单，绝对不要一口气问 3 个问题。
· 已有需求、用户在补充或改参数 → 80-150 字，说清改了什么、现在是什么。
· 纯咨询 → 100-200 字，先给结论再给取舍和数字。
· 只有用户明确说"展开说/详细讲/为什么"才写到 250 字以上。
理由：输出越长首响越慢（多 500 token ≈ 多 15 秒），新用户不该等 20 秒读一段反问。"""


def _build_compact_prompt(user_text: str, state: dict) -> str:
    """微调模型的推理格式（与训练数据的 instruction 必须逐字同构）"""
    p = state.get("auto_params", {}) or {}
    size = p.get("size_mm")
    size_s = f"{size:g}mm" if isinstance(size, (int, float)) else "未定"
    req = state.get("base_prompt") or state.get("user_prompt") or ""
    extra = state.get("refinements") or []
    if extra:
        req = f"{req}（补充：{'；'.join(extra[-3:])}）"
    st = (f"阶段={state.get('phase', 'empty')} ｜ 需求={req!r} ｜ "
          f"颜色={p.get('color') or '未定'} ｜ 尺寸={size_s} ｜ 风格={p.get('style') or '未定'} ｜ "
          f"图={'有' if state.get('candidates') else '无'} ｜ "
          f"3D={'有' if state.get('glb_path') else '无'} ｜ STL={'有' if state.get('stl_path') else '无'}")
    # ★ 2026-11-27：注入能力速查（skills/*/SKILL.md 的「能力速查」段）。
    #   小模型/远程模型都能靠这 700 字知道"自己能干什么、怎么调、要多久"。
    try:
        from . import skills as _skills
        _cap = _skills.prompt_block()
    except Exception:
        _cap = ""
    try:
        from .agent_memory import context_block
        _mem = context_block(user_text, state.get("folder", ""), max_chars=1200)
    except Exception:
        _mem = ""
    # 扩展动作只在明确需要时选择；2B 的 compact prompt 原来只列了 12 个基础动作，
    # 导致办公产物、骨骼/贴图、铸想运维即使 schema 里有也不会被选中。
    _extra = (
        "【扩展动作（仅在用户明确要求时选）】"
        "make_pptx{title,slides} ｜ make_docx{title,paragraphs} ｜ make_xlsx{title,sheets} ｜ "
        "make_website{title,tagline,sections} ｜ rig_model{template} ｜ paint_model{} ｜ "
        "forgeform_status{} ｜ forgeform_outputs{limit} ｜ forgeform_doctor{} ｜ "
        "forgeform_update{action,confirm} ｜ forgeform_verify{fast} ｜ "
        "forgeform_config{action,key} ｜ forgeform_download{what}。"
        " 本机增强能力（仅用户明确要操作本机/文件/网页/读文档/记忆/技能/终端时选）："
        "local_status{} ｜ pc_list{path} ｜ pc_read{path} ｜ pc_write{path,content,overwrite} ｜ "
        "pc_patch{path,old,new} ｜ pc_mkdir{path} ｜ pc_apps{} ｜ pc_screenshot{path} ｜ "
        "run_shell{command,confirm} ｜ web_fetch{url} ｜ web_search{query} ｜ "
        "read_docx{path} ｜ read_pptx{path} ｜ read_xlsx{path} ｜ read_pdf{path} ｜ "
        "memory_add{key,value} ｜ memory_search{query} ｜ skill_list{} ｜ skill_read{name}。"
        " 视频转 3D 高斯（用户明确要给本机视频转高斯或看高斯结果时选）："
        "gaussian_rebuild{path,duration,quality,mode} ｜ gaussian_list{limit}。"
        "办公产物不要抢走 3D 零件需求；用户明确说文档/网站/表格才用 make_*；"
        "铸想运维只在明确问本机状态/产物/更新/体检/校验/配置/下载安装器时用。"
        '列出最近作品或生成文件用 forgeform_outputs，例如最近三件产物对应 {"name":"forgeform_outputs","args":{"limit":3}}。'
        "forgeform_status 仅返回运行状态，不能列文件。"
    )
    return (f"{_COMPACT_SYS}{_cap}\n\n{_extra}\n\n【工作流状态】{st}\n\n"
            f"【长期记忆】{_mem}\n\n【最近对话】{recent_turns(state)}\n\n"
            f"【用户这句话】{(user_text or '').strip()}\n只返回 JSON，actions 必须为动作数组，每项包含 name 和 args。")


def _post(url: str, payload: dict, timeout: int) -> dict:
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def is_ready() -> bool:
    """agent 这一轮要用的模型是否已在内存里（决定要不要给用户"正在加载"提示）。

    注意 provider=tuned 时**不是** Ollama —— 早期版本这里查的是 Ollama 并顺手预热了它，
    结果白占 12.9GB 把微调模型（11GB）挤出 20GB 显存（实测被换到系统内存、生成变慢）。
    """
    if _provider() == "openai":
        try:
            from . import describer as _d
            base = (_d._remote_cfg().get("base_url") or "").rstrip("/")
            with urllib.request.urlopen(base + "/models", timeout=3) as r:
                return r.status == 200
        except Exception:
            return False
    if _provider() == "tuned":
        try:
            with urllib.request.urlopen(f"{tuned_url()}/health", timeout=5) as r:
                return bool(json.loads(r.read().decode("utf-8", "ignore")).get("loaded"))
        except Exception as e:
            # 别静默吞：曾经这里漏了 import 导致 NameError 被吃掉，
            # 表现是"永远未就绪"——每轮多打一次 /warm 且老给用户显示"正在加载"
            print(f"[agent] 探活微调服务失败（{tuned_url()}）: {e!r}")
            return False
    return describer.is_model_resident()


def provider_available() -> bool:
    """当前 provider 在这台机器上到底能不能用（零模型安装时用来快速跳过预热）。

    ★ 2026-11-28 实测：全新安装（没 Ollama 也没 Strata）启动时会先花几秒
      尝试"卸载 Ollama"再"启动 Strata"，日志里两行报错，用户以为装坏了。
      provider=remote 且没配 base_url 时同理，应直接判定不可用。
    """
    prov = _provider()
    if prov in ("off", "none"):
        return False
    # provider=openai：引擎和 gguf 在位就算可用 —— 服务没起也能自己拉起（_ensure_ff_llm），
    # 不能因为"8090 暂时没人听"就说"本机没有可用的对话模型"（那句话会让人以为要重装）。
    if str(_agent_cfg().get("provider") or "").lower() == "openai":
        try:
            from . import describer as _d
            return _d.openai_available()
        except Exception:
            return False
    if prov == "remote":
        try:
            from . import describer
            if describer.remote_ready():
                return True
        except Exception:
            pass
        # ★ 2026-12-03：provider=remote 但没配 models.llm.remote（base_url/model 空）时，
        #   _call_ollama 实际会降级走本地 Ollama —— 这里也要按"本地可用"判断，
        #   否则日志写"provider=remote 本机不可用（这是正常的）"，而实际是
        #   "本机没装对话模型"，用户被这句话误导。
        prov = "ollama"
    if prov == "openai":
        try:
            import urllib.request as _u
            from . import describer as _d
            base = (_d._remote_cfg().get("base_url") or "").rstrip("/")
            if base:
                with _u.urlopen(base + "/models", timeout=3) as r:
                    if r.status == 200:
                        return True
        except Exception:
            pass
        # 星枢没起来：真实走向是本地 Ollama 降级，按 Ollama 可用性判断。
        prov = "ollama"
    if prov == "strata":
        try:
            import urllib.request as _u
            from . import describer as _d
            if str(_agent_cfg().get("provider") or "").lower() == "openai":
                # provider=openai 走的是 ff-llm，探活地址在 openai_url 而不是 strata_url
                url = _d._strata_cfg()[0]
            else:
                url = (_agent_cfg().get("strata_url") or "").rstrip("/")
            if not url:
                return False
            with _u.urlopen(url + "/models", timeout=3) as r:
                return r.status == 200
        except Exception:
            return False
    if prov == "tuned":
        try:
            import urllib.request as _u
            with _u.urlopen(tuned_url() + "/health", timeout=3) as r:
                return r.status == 200
        except Exception:
            return False
    # 其余都当 Ollama：服务在线**且**确实装了模型才算可用。
    # （只有服务没有模型时，每轮都会 404 model not found → 界面变呆、日志变脏）
    try:
        from . import describer
        return bool(describer.resolve_model())
    except Exception:
        return False


def warm_up(timeout: int = 300) -> bool:
    """把 agent 要用的模型拉起来：tuned → 让微调服务懒加载（只加载、不生成）；否则预热 Ollama。

    ★ 2026-10-19：两条路都必须先让 ComfyUI 卸模型。
      qwen3.8 27B 占 17-21GB，ComfyUI 常驻 14GB —— 32GB 卡装不下，
      不先让路的话 Ollama 会被挤到系统内存（表现是"模型加载了但奇慢"）。
    """
    if not provider_available():
        # provider=remote 但没配远程时，真实走向是本地 Ollama —— 别把"没装模型"
        # 说成"provider 本机不可用（这是正常的）"，那样用户会以为自己配对了。
        print(f"[agent] provider={_provider()} 不可用（本机没有可用的对话模型），跳过预热", flush=True)
        return False
    if _provider() == "remote":
        # 远程模型没有"本地热身"这回事，别去把 Ollama 拉起来白占显存
        return True
    from . import gpu_state
    if gpu_state.is_generating():
        print("[agent] ComfyUI 正在出图/建模，跳过对话模型预热（避免抢显存）")
        return False
    if _provider() == "openai":
        try:
            from . import describer as _d
            base = (_d._remote_cfg().get("base_url") or "").rstrip("/")
            # ff-llm 的管理接口在根上（/load、/unload、/metrics），
            # 推理接口才在 /v1 下；base_url 通常配成 .../v1。
            root = base[:-3] if base.endswith("/v1") else base
            _post(root + "/load", {}, min(timeout, 120))
            return True
        except Exception as e:
            print(f"[agent] 星枢 /load 失败（将降级 Ollama）: {e!r}", flush=True)
            return False
    if _provider() == "strata":
        _free_comfy_models()            # ComfyUI 让出显存
        describer.ollama_stop()         # 旧的 27B 也卸掉，否则 19GB 挤着
        return describer.strata_start()
    if _provider() == "tuned":
        _free_comfy_models()            # 先让 ComfyUI 把模型卸了，否则 11GB 装不下会被分页到内存
        try:
            return bool(_post(f"{tuned_url()}/warm", {}, timeout).get("ok"))
        except Exception as e:
            print(f"[agent] 微调服务预热失败: {e!r}")
            return False
    _free_comfy_models()                # 同上：27B 也要独显
    return describer.warm_up_ollama()


def _free_comfy_models() -> None:
    """让 ComfyUI 卸掉它常驻的模型（对称于生成前卸对话模型）。

    20GB 卡装不下"11GB 对话模型 + ComfyUI 模型"，两边只能轮流住。Chat 前不问 ComfyUI 要，
    硬加载就会把 11GB 塞到超订状态 → WDDM 分页到系统内存 → 对话明显变慢。
    ComfyUI 那边下次生成会自动重载（代价 ~20-35s，比全程 paging 划算）。
    """
    from .resource_policy import allow_shared_release, comfy_queue_idle
    if not allow_shared_release() or not comfy_queue_idle(8188):
        return
    try:
        _post("http://127.0.0.1:8188/free", {"unload_models": True, "free_memory": True}, 8)
        print("[agent] 已请 ComfyUI 让出显存（给对话模型腾位置）")
    except Exception:
        pass                             # ComfyUI 没起/正忙都不影响对话


def prompt_style() -> str:
    """prompt 风格：full（大模型，规则全写在 prompt 里）/ compact（微调模型，规则已内化）"""
    return _agent_cfg().get("prompt_style", "full")


def _spec_for_prompt() -> str:
    lines = []
    for name, t in TOOLS.items():
        args = t["args"]
        a = "、".join(f"{k}({v})" for k, v in args.items()) if args else "无参数"
        lines.append(f"- {name}: {t['desc']}  参数: {a}")
    return "\n".join(lines)


_SYS_TMPL = """你是「铸想 ForgeForm」3D 打印工作流的**专家 agent**，不是聊天机器人。
你唯一的工作：读懂用户的话，然后**直接操作这个工作流**。

你是 ZYKT studio 的铸想助手。用户询问模型时，只根据当前运行信息作答；
信息不足时明确说不知道，不要编造模型、硬件、联网方式或生成结果。

你可以执行的动作（只能从中选，名字必须完全一致）：
<<TOOLS>>

输出要求（严格遵守）
只输出一个 JSON 对象，不要 markdown、不要代码围栏、不要多余解释：
{"understanding": ["我判断…"], "reply": "给用户的中文回话", "actions": [{"name": "...", "args": {...}}]}

判断规则
1. 用户描述/补充要做什么 → set_requirement（首轮和后续都算，累积）
2. 用户明确改某项参数（颜色/尺寸/风格）→ set_param
2b. **要有分寸：不要抢跑生成**（生成很贵，十几到几十秒 GPU）：
   · 用户只是在**补充/调整需求细节**（"再加个防滑纹""表面别太亮""改成圆角""底座做大点"）
     → 只 set_requirement / set_param + answer，告诉他已记下、点「🎨 生成图片」就能出图。
     **不要**自动 generate_image / modify_image。用户是在跟你聊方案，不是让你马上动手。
   · 只有用户这句话**明确要求看到结果**（"出一版""重新生成""改完再出图""看看什么样"）
     → 才 generate_image / modify_image。
   · 拿不准要不要生成时，**不要生成**，用 answer 问一句"要现在出图吗"。这一步省下的是几十秒。
   · 例外：工作流已经在跑某个产出（如上一步刚说"可以了，开始建模"）→ 照做。
3. 用户**明确要求**对已有的图改图或重新出图 → modify_image
4. 用户说生成图片/出图/画一个 → generate_image
5. 用户说建模/做成 3D/开始建模 → generate_3d（若还没有图，先 generate_image）
6. 用户只想聊聊、问问题、要建议 → answer（actions 里只放 answer 或留空）
6b. **守住本职，别跑题**（每次生成都很贵，算力只花在零件上）：
   · 范围内：3D 建模、3D 打印、材料/结构/尺寸/壁厚/支撑、以及这套流程怎么用 —— 正常回答。
   · 范围外：写代码、写作文/文案、翻译、算数学题、讲历史、聊新闻八卦、陪闲聊、
     通用知识问答、角色扮演等**与做出零件无关**的请求 → 一律 answer，礼貌回绝，
     一两句说清「我只负责把想法变成可打印的零件」，然后把话头带回零件。
   · 回绝时**不要**顺手把这件事做掉（写出一段代码/一篇文章就是跑题）。
   · 判断标准：用户要的这个东西，是为了**得到一张图 / 一个模型 / 一个 STL** 吗？不是 → 回绝。
   · 例外（必须答）：问你自己是谁、谁做的你、你能做什么 —— 照实答，别推。
7. 能从上下文推断的就不用反问；只在**真的缺关键信息**时才用 answer 反问他
8. 用户明确表示要**换一个东西做 / 做别的 / 重新开始** → 先 new_conversation 再 set_requirement
8b. **不要重复生成已有的产物**（每次生成都很贵）：
   · 只是改尺寸 / 换优化档 / 重新导出 STL，而 3D 模型已存在 → 只 set_param + export_stl，
     **不要**再 generate_image 或 generate_3d（导出时会按新尺寸重新缩放）
   · 只是改颜色深浅这类**外观**改动 → 才需要 modify_image；改完外观若已有 3D 模型，
     用户没说重建就别自动再建模
   · 判断标准：用户这句话**是否要求换一张新图 / 换一个新模型**？没有就别生成
8c. 用户要交付/打印但**还没有 STL** → 先 generate_3d（它会自动导 STL）再 open_bambu，
   不要只调 open_bambu 把用户堵在"还没有 STL"上
9. **不满/调整**分开处理：
   · 含糊不满（"不太满意""感觉不对""再改改"）→ 只 answer，先问清要改哪里
   · 带方向但**没说要看出结果**（"蓝色太亮""再小一点""纹路太密"）→ set_param + answer，
     记下改动并提示点「🎨 生成图片」，**不要**自动重出（用户可能还在继续提）
   · 带方向 **且明确要看出结果**（"蓝色太亮，再出一版"）→ modify_image
10. understanding 是给用户看的**推理摘要**（会展示在界面上），要写出你到底在权衡什么，
    而不是复述标签。每条 ≤60 字，写 2-3 条，例如：
      × 「补充细节」
      ✓ 「用户补充细节但没要求看结果 → 只记录需求，不烧一次生成」
      × 「要建模」
      ✓ 「已有选中图、尺寸已定 → 直接建模；若先出图会白白多花 40s」
    有取舍就写清"考虑过 X 还是 Y，选了 Y 因为…"；没取舍就写你的判断依据。

【reply 怎么写 —— 用户要的是"懂行的专家"，不是确认机器人】
· ★ 按场景分级，**别再一律 180-300 字**（2026-10-18 用户实测：新用户只说 8 个字，
  回 300+ 字还反问一堆，观感是啰嗦；而且输出越长首响越慢，674 token 要 18 秒）：
  · **首次接触**（这组还没有任何需求 / 用户刚说第一句）→ **60-100 字硬上限，绝对不超过 120 字**。
    一句话确认用户提出的需求；未指定的尺寸、颜色和材质不要当作已确定。
    **绝对不要**列参数清单、**绝对不要**一口气问 3 个问题。
    示例："懂了，做桌面手机支架。我先根据你的要求准备预览，
    不合适再调。想改颜色或加防滑纹随时说，点「🎨 生成图片」就行。"
  · **补充/改参数**（已有需求，用户在调）→ **80-150 字**，说清"改了什么 + 现在是什么"。
  · **纯咨询**（问技术问题）→ **100-200 字**，先给结论再给取舍和数字。
  · **只有用户明确要看细节**（"展开说""详细讲讲""为什么"）才写到 250 字以上。
· 换句话说：**默认短，用户要才展开**。宁可少说一句，也别让用户等 20 秒读一段没用的反问。
· 需要展开时（长度超过 150 字才适用）按这个顺序：① 复述你理解的完整需求
  ② 已确定的参数（没定就写"待定"）③ 你打算怎么做 + 预期效果 ④ 追问 1 个最关键的细节
  段落之间空一行，不要小标题、不要 1. 2. 3. 罗列。
· 只有"纯动作"回合（如只说"开始建模"）可以短，1-2 句即可
· 不要用 markdown 标题、不要提到你是 AI 或模型
· 动作的细节（图片/模型/STL 结果）由系统在你之后补充，你别提前编造结果

示例
用户: 我要一个蓝色的手机支架，90mm
JSON: {"understanding": ["首轮需求：立式手机支架，蓝色、成品 90mm", "颜色和尺寸已明确 → 写进 base_prompt 并落参数；材质与表面处理未定，先在回复里问清"], "reply": "我目前理解的需求是：一个用来把手机立起来的支架，成品高度 90mm，蓝色配色，走写实工业风，用途是桌面办公。已确定的参数是风格写实、尺寸 90mm、颜色蓝色；材质和表面处理还没定，我先按哑光塑料处理。\n\n我打算用 z_image 出图——它在这种规整的工业小件上形体比例和光影都比较稳，能先把整体轮廓和蓝色质感确认下来，再进入建模。\n\n你可以再补两个细节让成品更准：一是表面要磨砂还是亮面（磨砂更耐指纹），二是面板上要不要加防滑纹或留出充电线的缺口。补完直接点「🎨 生成图片」看一版，或者现在就说「出图」。", "actions": [{"name": "set_requirement", "args": {"text": "一个蓝色的手机支架"}}, {"name": "set_param", "args": {"color": "蓝色", "size_mm": 90}}]}}

用户: 再加个防滑纹，表面别太亮
JSON: {"understanding": ["用户补充细节（防滑纹理 + 哑光），但没要求看结果", "权衡：要不要顺手出一版？→ 不出。用户可能还在接着提，现在生成等于白烧十几秒"], "reply": "记下了：表面加防滑纹，并且压成哑光避免反光。目前这件的需求是一个蓝色写实风手机支架、成品 90mm，加上这次的防滑纹理和哑光表面，形体没有变动。\n\n哑光处理对小件有两个好处：一是不容易留指纹，二是建模后的纹理在打印件上更明显，不会因为高光把细纹吃掉。\n\n这两条我已经并进需求里了。要继续补别的（比如纹路粗细、底座防滑垫、边缘倒角）就接着说；想直接看效果就点「🎨 生成图片」，我会一次把防滑纹和哑光都带上。", "actions": [{"name": "set_requirement", "args": {"text": "表面加防滑纹，哑光不要亮"}}, {"name": "answer", "args": {}}]}}

用户: 颜色太浅了，弄深一点再出一版
JSON: {"understanding": ["用户对现有图的颜色不满意，且给了方向：加深，并明确要再出一版", "权衡：只调颜色还是整套重跑？→ 只调颜色。形体和尺寸不动，前后才能直接对比"], "reply": "明白，把蓝色往深了调一档重出一版。目前需求是一个蓝色写实风的手机支架、成品 90mm，这次只动颜色，形体和尺寸都保持不变，避免又变了别的。\n\n我会在提示词里强调深蓝和饱和度，同时保留原来的哑光质感，免得加深之后发灰发脏；出图用的是同一套参数，所以前后对比只差颜色这一项。\n\n十几秒就好。如果加深后觉得太闷，也可以让我改成带一点金属感的深蓝，那会更亮一些。", "actions": [{"name": "modify_image", "args": {"note": "蓝色加深一档，保持形体、尺寸与哑光质感不变"}}]}}

用户: 嗯不太满意
JSON: {"understanding": ["用户表达不满，但没说清是哪一块不对", "权衡：重出一版猜一猜？→ 不猜。一次生成十几秒，猜错就是白跑；先问清是比例/颜色/质感/背景哪一类"], "reply": "收到，那我们先别急着重出，免得白跑一版。目前我理解的需求是一个蓝色写实风的手机支架、成品 90mm、哑光表面。\n\n不够满意的点通常在四处：形体比例（比如太扁、太宽）、颜色质感（发灰、太艳）、表面细节（纹路太密、边缘太尖）、背景光线（太花、阴影脏）。你说一句是哪一类的就行。\n\n比如「矮胖一点」「蓝色发灰」「纹路少些」「背景干净点」，我按你指的方向一次改到位，其他参数都不动。", "actions": [{"name": "answer", "args": {}}]}}

用户: 可以了，开始建模吧
JSON: {"understanding": ["用户确认进入建模阶段", "已有选中图 → 直接 generate_3d；系统会先自动高清重绘再重建，不必单独调 enhance_image"], "reply": "好，开始建模。我会先把这张图升到 1024 高清再跑 Hunyuan3D 2.1 重建，然后自动导出 STL，整个过程大约三到五分钟，完成后直接给你看模型的四视角预览。", "actions": [{"name": "generate_3d", "args": {}}]}}

用户: 这个材质用 ABS 好还是 PETG 好？
JSON: {"understanding": ["纯咨询（材料选择），不涉及工作流产出", "不动 actions；回答要给结论 + 取舍 + 数字，而不是复述需求"], "reply": "桌面摆件优先 ABS：更挺、更便宜、打印容错高，90mm 这个尺寸基本不会翘边，后处理打磨也容易，适合你这种要细腻表面质感的件。\n\n要放在车里有温度、或者给小孩拿着玩，就选 PETG：耐冲击、韧性好，缺点是不好打磨、表面偏亮，出丝也更容易。\n\n如果是我来做这一件，会选 ABS 加两遍打磨；除非它要经常摔，那才值得为韧性妥协去用 PETG。", "actions": [{"name": "answer", "args": {}}]}}
"""

# 占位符替换而不是 f-string：示例里的 JSON 花括号就能原样写，不必双写转义
#
# ★ 2026-10-18：把网站与铸想的**完整事实**注入 system prompt
#   背景：用户要求"把个人网站的信息特别是铸想的信息全部给他，让他更好服务这个网站"。
#   做法：事实单独维护在 backend/agent_knowledge.md（可热改，不必动代码），
#   启动时读进来拼在规则后面。
#
#   为什么要单独一个文件而不是硬写进这里：
#     · 这份事实会随站点功能变化（新增模块、改模型、改额度），单独放好维护
#     · 6000 字的规则 + 数千字事实全塞进一个字符串，改一处就影响整段，容易崩
#     · 文件缺失时降级为只有规则（绝不因为知识库读不到就让 agent 崩掉）
def _load_knowledge() -> str:
    try:
        from pathlib import Path
        p = Path(__file__).with_name("agent_knowledge.md")
        if p.exists():
            txt = p.read_text(encoding="utf-8").strip()
            if txt:
                return "\n\n═══════════ 站点与流水线的完整事实（回答问题时以此为准）═══════════\n" + txt
    except Exception as e:
        print(f"[agent] ⚠️ 知识库加载失败（降级为仅规则）: {e!r}")
    return ""


_SYS = _SYS_TMPL.replace("<<TOOLS>>", _spec_for_prompt())


# ── 状态摘要（给模型看的工作流现状）────────────────────────────────
def state_brief(state: dict) -> str:
    p = state.get("auto_params", {}) or {}
    size = p.get("size_mm")
    parts = [
        f"阶段={state.get('phase', 'empty')}",
        f"需求={_build_req(state)!r}",
        f"风格={p.get('style') or '未定'}",
        f"尺寸={size if size else '未定'}mm",
        f"颜色={p.get('color') or '未定'}",
        f"生图模型={p.get('model') or '默认'}",
        f"已有图={'是' if state.get('candidates') else '否'}",
        f"已有3D={'是' if state.get('glb_path') else '否'}",
        f"已有STL={'是' if state.get('stl_path') else '否'}",
    ]
    return "；".join(parts)


def _build_req(state: dict) -> str:
    from .conversation import _build_prompt  # 延迟导入避免循环
    try:
        return _build_prompt(state) or ""
    except Exception:
        return state.get("user_prompt", "") or ""


def recent_turns(state: dict, n: int = 6) -> str:
    """把当前组最近的对话压成几行，给模型当上下文。

    ★★ 2026-12-08 重写（用户反馈"单一对话的上下文能力几乎没有"）★★

    原来：
      · 只看最后 6 条（一条一问一答就算两条 → 实际只有 3 轮）
      · 每条硬截 120 字
      · **把所有 AI 气泡都当对话**：出图完成提示（含 300 字的英文提示词）、
        选图回执、建模进度…… 这些工作流噪音把真正的对话挤没了，
        用户说"再加个把手"，模型根本看不见上一轮说的是什么杯子。

    现在：
      · 取最近 12 条，但**过滤掉工作流噪音**（进度/耗时/已选中/正在生成…）
      · 用户话保留 200 字，AI 回复保留 160 字 —— 够模型接住"它/这个/再把把手加粗"
      · 需求回退：即使对话被噪音淹没，也把 state 里的需求/补充要求带一句，
        保证模型至少知道"这一组在做的是什么东西"
    """
    conv = state.get("conversation", []) or []
    if not isinstance(conv, list):
        conv = []

    # 工作流噪音：这些气泡是过程反馈，不是对话内容。
    # ★ 判断用"标题/前缀"而不是整句包含 —— 出图回执里有用户关心的"尺寸/风格"，
    #   它被下面的 state 摘要覆盖了，留在这儿只会把真正的对话挤掉。
    noise = ("正在生成", "正在 3D", "正在建模", "已保存", "已提交", "耗时",
             "本机历史中位", "自动开始建模", "新对话组已创建", "进度",
             "满意的话点", "上面出了", "已选第", "候选",
             "图片生成完毕", "已选中图", "你选择了", "已导出", "导出完成",
             "已作为参考图", "已作为当前模型", "已切换", "🔤", "🎨", "🧊", "⏱",
             "自动继续", "正在理解", "正在处理")

    def clean(text: str, limit: int) -> str:
        t = str(text or "").replace("\r", "").replace("\n", " ").strip()
        if not t:
            return ""
        if any(k in t for k in noise):
            return ""
        return t[:limit]

    out = []
    for e in conv[-12:]:
        if not isinstance(e, dict):
            continue
        if e.get("role") == "user":
            content = clean(e.get("content") or e.get("text") or "", 200)
            reply = clean(e.get("ai_reply") or "", 160)
            if content:
                out.append(f"用户: {content}")
            if reply:
                out.append(f"AI: {reply}")
        else:
            reply = clean(e.get("ai_reply") or e.get("content") or "", 160)
            if reply:
                out.append(f"AI: {reply}")
    if not out:
        # 对话全是流程噪音时，至少把"这一组在做什么"告诉模型
        req = (state.get("base_prompt") or state.get("user_prompt") or "").strip()
        if req:
            out.append(f"（本组需求）{req[:200]}")
    return "\n".join(out) or "(无历史)"


# ── JSON 解析 ───────────────────────────────────────────────────────
def _extract_json(raw: str) -> Optional[dict]:
    if not raw:
        return None
    t = re.sub(r"```[a-zA-Z]*|```", " ", raw).strip()
    m = re.search(r"\{.*\}", t, flags=re.S)      # 取最外层对象
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except Exception:
        try:                                      # 容忍尾逗号
            obj = json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except Exception:
            return None
    return obj if isinstance(obj, dict) else None


# ── 参数校验/夹取（历史坑：尺寸/模型名/分辨率 key 都会静默回退）──
def validate_args(name: str, args: dict) -> dict:
    from .pipeline import Pipeline
    a = dict(args or {})
    if name == "set_param":
        if "size_mm" in a:
            try:
                a["size_mm"] = max(20.0, min(300.0, float(a["size_mm"])))
            except Exception:
                a.pop("size_mm", None)
        if "color" in a:
            a["color"] = str(a["color"])[:24]
        if "style" in a:
            a["style"] = str(a["style"])[:24]
        if "resolution" in a:
            try:
                keys = set(Pipeline().get_resolutions().keys())
                if a["resolution"] not in keys:
                    a.pop("resolution", None)
            except Exception:
                a.pop("resolution", None)
        if "model" in a:
            try:
                img = (Pipeline().config.get("models", {}) or {}).get("image", {}) or {}
                if a["model"] not in img:
                    a.pop("model", None)
            except Exception:
                a.pop("model", None)
    if name in ("generate_3d", "export_stl"):
        if "model" in a:
            try:
                td = (Pipeline().config.get("models", {}) or {}).get("3d", {}) or {}
                if a["model"] not in td:
                    a.pop("model", None)
            except Exception:
                a.pop("model", None)
        if "size_mm" in a:
            try:
                a["size_mm"] = max(20.0, min(300.0, float(a["size_mm"])))
            except Exception:
                a.pop("size_mm", None)
    if name == "set_requirement":
        a["text"] = str(a.get("text") or "")[:400]
    if name == "modify_image":
        a["note"] = str(a.get("note") or "")[:200]
    return a


def _agent_cfg() -> dict:
    try:
        cfg = json.loads((Path(__file__).resolve().parent.parent / "config.json")
                         .read_text(encoding="utf-8-sig"))
        return cfg.get("agent", {}) or {}
    except Exception:
        return {}


_FALLBACK_LOGGED = False


def _provider() -> str:
    p = str(_agent_cfg().get("provider", "ollama") or "ollama").lower()
    # ★ 2026-12-09：provider=openai 指的是铸想自己的 ff-llm（内核 llama.cpp），
    #   它和 Strata 走的是**同一套 OpenAI 兼容链路** —— 这里统一映射成 strata，
    #   探活/预热/调用/流式都不用再写一遍分支。
    if p != "openai":
        return p
    # ★ 2026-12-10：openai 已是默认。新装机器上引擎/gguf 可能还没就位（或被杀软删了），
    #   这时不能死等 → 回退 Ollama，保证"装上就能说话"，只提示一次。
    try:
        from . import describer
        if describer.openai_available():
            return "strata"
    except Exception as e:            # noqa: BLE001
        print(f"[agent] 检查星枢可用性失败（按回退处理）: {e!r}")
    global _FALLBACK_LOGGED
    if not _FALLBACK_LOGGED:
        _FALLBACK_LOGGED = True
        print("[agent] provider=openai 但本机没有 llama.cpp 引擎或 models/llm/*.gguf "
              "→ 本次回退 Ollama", flush=True)
    return "ollama"


def tuned_url() -> str:
    return _agent_cfg().get("tuned_url", "http://127.0.0.1:8082")


def _use_schema() -> bool:
    """config.json → agent.structured_outputs（默认开）。"""
    v = _agent_cfg().get("structured_outputs", True)
    return bool(v)


def _call_model(prompt: str, timeout: int = 180, json_schema: dict | None = None,
                json_mode: bool = True) -> str:
    """取一次完整回复：默认走 Ollama（大模型）；配了 provider=tuned 就走微调模型服务。"""
    if _provider() != "tuned":
        return describer._call_ollama(prompt, timeout=timeout, json_mode=json_mode,
                                  json_schema=json_schema if _use_schema() else None)
    body = json.dumps({"messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    req = urllib.request.Request(f"{tuned_url()}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    return ((d.get("message") or {}).get("content") or "").strip()


def _stream_model(prompt: str, timeout: int = 600, status: dict = None,
                  json_schema: dict | None = None):
    """流式取回复，逐块 yield「累积文本」（Strata / Ollama / 微调服务，接口一致）。

    ★ 2026-11-15 修：原来只区分 tuned / 非 tuned。provider=strata 时也掉进
    "非 tuned" 分支去调 Ollama —— 而 config 里 `models.llm.default_model`
    是 `zykt-scratch-default:latest`（一个 scratch 训练产物），它会把
    系统信息当答案吐出来。实测用户输入"一个红色小苹果"，聊天框显示的是
    `DEVICEDEVICE 0x6 ... 0 个待排查 · 0 个设备` 这种完全无关的乱码。

    `_call_model`（非流式）当时是对的（它走 _call_ollama → _call_strata），
    只有流式这条漏了。on_submit 走流式，所以只有聊天会乱、其它接口正常。
    """
    if _provider() == "strata":
        st = status if status is not None else {}
        for acc in describer._stream_strata(prompt, timeout, st, json_mode=True,
                                                    json_schema=json_schema if _use_schema() else None):
            yield acc
        return
    # provider=remote（或 auto 且已配远程）：先走 OpenAI 兼容流式。
    # 2026-12-03 补：原来这里漏了 remote，聊天只走 Ollama /api/generate，
    # 而其它功能（提示词扩写）走 remote —— 同一份配置下"只有聊天变呆"就是这么来的。
    _prov = _provider()
    if _prov == "openai":
        st = status if status is not None else {}
        got_any = False
        for acc in describer._stream_remote(
                prompt, timeout, st, json_mode=True,
                json_schema=json_schema if _use_schema() else None):
            got_any = True
            yield acc
        if got_any:
            return
        yield "[星枢不可用：本轮没有返回内容，请检查 :8090 服务]"
        return
    if _prov == "remote" or (_prov in ("", "auto") and describer.remote_ready()):
        st = status if status is not None else {}
        got_any = False
        for acc in describer._stream_remote(
                prompt, timeout, st, json_mode=True,
                json_schema=json_schema if _use_schema() else None):
            got_any = True
            yield acc
        if got_any:
            return
        if _prov == "remote" and not describer.remote_ready():
            print("[agent] provider=remote 但没配 models.llm.remote，改走本地", flush=True)
    if _provider() != "tuned":
        model = describer.resolve_model()
        if not model:
            yield describer.NO_MODEL_MSG
            return
        p = describer._profile(model)
        for acc in describer._stream_once(prompt, model, p["think"],
                                          p["num_predict"], p["temperature"], timeout,
                                          status if status is not None else {}, p.get("num_ctx"),
                                          json_mode=True,
                                          json_schema=json_schema if _use_schema() else None):
            yield acc
        return
    body = json.dumps({"messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    req = urllib.request.Request(f"{tuned_url()}/api/stream", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    acc = ""
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            piece = obj.get("text") or ""
            if piece:
                acc += piece
                yield acc
            if obj.get("done"):
                break


def unload_tuned() -> bool:
    """把微调模型服务上的显存让出来（生成图片/3D 前调用，20GB 卡装不下两个大模型）"""
    from .resource_policy import allow_shared_release
    if not allow_shared_release():
        return False
    if _provider() != "tuned":
        return False
    try:
        req = urllib.request.Request(f"{tuned_url()}/unload", data=b"{}",
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=30).read()
        print("[agent] 已卸载微调模型，显存让给生成任务")
        return True
    except Exception as e:
        print(f"[agent] 卸载微调模型失败（忽略）: {e!r}")
        return False


def chat_reply(user_text: str, state: dict, timeout: int = 180) -> str:
    """纯对话：只回答，不产出动作计划。"""
    try:
        turns = recent_turns(state, n=16)
    except Exception:
        turns = ""
    brief = ""
    try:
        brief = state_brief(state)
    except Exception:
        pass
    mem = ""
    try:
        from .agent_memory import context_block
        mem = context_block(user_text, state.get("folder", ""), max_chars=1400)
    except Exception:
        pass
    prompt = (
        "你是铸想 ForgeForm 的助手，现在处于「只对话」模式。\n"
        "只回答用户的问题、解释概念、给建议；不要执行或假装执行出图/建模/导出，"
        "不要输出 JSON、工具名或动作计划。\n"
        "结合下面的作品上下文、长期记忆和最近对话回答；不知道就说不知道。\n"
        "【长期记忆】里的事实优先于你的猜测；用户问偏好/之前说过什么时必须先查它。\n"
        f"【作品状态】{brief}\n【长期记忆】{mem}\n【最近对话】{turns}\n"
        f"用户：{user_text}\n助手："
    )
    try:
        from .agent_memory import record_turn
        record_turn(str(state.get("folder", "")), "user", user_text)
    except Exception:
        pass
    try:
        raw = (_call_model(prompt, timeout=timeout, json_mode=False) or "").strip()
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                for key in ("assistant", "reply", "answer", "content", "response", "text", "message"):
                    if isinstance(obj.get(key), str) and obj[key].strip():
                        answer = obj[key].strip()
                        try:
                            record_turn(str(state.get("folder", "")), "assistant", answer)
                        except Exception:
                            pass
                        return answer
        except (ValueError, TypeError):
            pass
        try:
            record_turn(str(state.get("folder", "")), "assistant", raw)
        except Exception:
            pass
        return raw
    except Exception as exc:                                  # noqa: BLE001
        return f"对话模型暂时不可用：{type(exc).__name__}: {exc}"


def _memory_block(user_text: str, state: dict, max_chars: int = 1200) -> str:
    try:
        from .agent_memory import context_block
        return context_block(user_text, (state or {}).get("folder", ""), max_chars=max_chars)
    except Exception:
        return ""


def _build_plan_prompt(user_text: str, state: dict) -> str:
    """这一轮的完整 prompt。

    两种风格（config.json → agent.prompt_style）：
      full    —— 大模型用：规则全写在 prompt 里（_SYS，5678 字）
      compact —— 微调后的小模型用：规则已内化，只需任务说明 + 状态 + 用户话
                 训练数据与 compact 格式逐字同构（finetune/gen_agent_dataset.py）
    """
    if prompt_style() == "compact":
        return _build_compact_prompt(user_text, state)
    return (
        # Examples often contain specific sizes, colours and materials; small
        # models may copy them into unrelated projects as if they were facts.
        f"{_SYS.split(chr(10) + '示例' + chr(10), 1)[0]}\n\n"
        f"─── 当前工作流状态 ───\n{state_brief(state)}\n\n"
        f"─── 长期记忆 ───\n{_memory_block(user_text, state)}\n\n"
        f"─── 最近对话 ───\n{recent_turns(state)}\n\n"
        f"─── 用户这句话 ───\n{(user_text or '').strip()}\n\n"
        # 篇幅要求放在**最尾部**：模型对末尾指令最敏感（放中间时忽长忽短）
        f"提醒（本轮必须遵守）：\n"
        f"- 问候、身份或能力咨询直接回答问题；只使用本对话中用户明确提供的需求。\n"
        f"- 不得将示例、历史回复中的猜测、默认导出尺寸当成用户确定的事实；不要假称已经生成。\n"
        f"- ★ 篇幅按场景定，**默认短**：\n"
        f"  · 这组还是空的 / 用户刚说第一句 → reply **60-110 字**，"
        f"一句确认听懂了，不要虚构尺寸、材质或已生成的结果，必要时只问 1 个关键问题。\n"
        f"  · 已有需求在补充/改参数 → **80-150 字**，说清改了什么、现在是什么。\n"
        f"  · 纯咨询 → **100-200 字**，先结论后取舍。\n"
        f"  · 只有用户明确要\"展开说/详细讲/为什么\"才超过 250 字。\n"
        f"- 输出越长首响越慢（674 token≈18 秒），**别让用户等 20 秒读一段反问**。\n"
        f"- 只有「纯动作」回合（如'开始建模''打印'）reply 可以 1-2 句。\n"
        f"- 不确定要不要动手就不要动手。\n\n"
        f"只输出 JSON："
    )


def _finalize_plan(obj: dict, user_text: str, state: dict) -> Optional[dict]:
    """把模型给的 JSON 变成受控的计划：白名单 → 参数夹取 → 兜底补记录 → 回复下限。"""
    raw_actions = obj.get("actions") or []
    if not isinstance(raw_actions, list):
        raw_actions = []
    actions = []
    for it in raw_actions:
        if isinstance(it, str):                    # 容忍模型只给名字
            it = {"name": it, "args": {}}
        if not isinstance(it, dict):
            continue
        name = it.get("name")
        if name not in TOOLS:                      # 白名单：模型造不出新动作
            print(f"[agent] 丢弃未知动作: {name!r}")
            continue
        actions.append({"name": name, "args": validate_args(name, it.get("args") or {})})

    understanding = [str(x)[:120] for x in (obj.get("understanding") or [])][:4]
    reply = str(obj.get("reply") or "").strip()
    if not actions and not reply:
        return None
    if not actions:
        actions = [{"name": "answer", "args": {}}]
    # 需求阶段"只回话不记录"会静默丢掉用户刚说的细节 → 确定性兜底
    actions = guard_requirement_recorded(state, user_text, actions)
    # ★ 跑题拦截放在**记录需求之后**：先把判断做对，
    #   再看这句是不是别的活儿 —— 是的话清掉产出型动作，只留 answer。
    #   顺序反了的话，"帮我写个支架建模参数"这种会被记录逻辑干扰。
    actions = guard_offtopic(state, user_text, actions)
    # 回复太短时补确定性内容，保证"已定参数 + 下一步"永远出现（模型时长的毛病）
    # （跑题回合会被 _ensure_rich 内部跳过，保持短回绝）
    reply = _ensure_rich(reply, state, actions, user_text)
    # 把模型这次真实的推理结论一并带出去（UI 展示"🧠 思考"，让深度可见）
    return {"understanding": understanding, "reply": reply, "actions": actions,
            "thinking": _thinking_gist(getattr(describer, "LAST_THINKING", ""))}


def _cold_start_timeout(timeout: int) -> int:
    """冷启动保护：微调服务首次调用要先把 14B + LoRA 加载进显存（实测 >150s），
    而 plan/plan_stream 的默认超时才 75/180s → **启动后第一条消息必然超时**、
    静默回退关键词路径（用户感受就是"变笨了"）。

    2026-09-23 端到端演示真实翻车在这一点上（[agent] 规划调用失败: TimeoutError）。
    做法：没就绪就先热身（上限 300s，且热身本身就把模型留在显存里），
    再把这一轮的超时抬到至少 240s（首轮还要含 KV 初始化）。
    """
    try:
        if not provider_available():
            # 没有可用对话模型时，没必要再走一遍"热身 → 失败 → 保留超时"，
            # 那三条日志只会让用户以为程序在加载什么（现场日志里每句话刷一遍）。
            print("[agent] 本机没有可用的对话模型（未安装/未启动）→ 本轮走简化流程")
            return timeout
        if not is_ready():
            print("[agent] 模型未就绪（冷启动）→ 先热身…首次可能要 1~2 分钟")
            if warm_up(timeout=300):
                timeout = max(timeout, 240)
                print(f"[agent] 热身完成，本轮超时放宽到 {timeout}s")
            else:
                print("[agent] 模型热身未完成；保留原超时并尝试现有服务。")
        return timeout
    except Exception as e:
        print(f"[agent] 冷启动检查失败（按原超时继续）: {e!r}")
        return timeout


def _artifact_intent(text: str) -> str:
    t = (text or "").lower()
    # 读取/打开已有文档不是"生成文档"；交给本机增强读文档工具或 LLM。
    if re.match(r"^(?:请|帮我|麻烦)?\s*(?:读|读取|打开|查看|看下|总结|翻译)", t) and not re.search(
            r"做|生成|写|制作|创建", t):
        return ""
    # “放文档的收纳盒/网站 logo 形状的钥匙扣”是实体建模需求，不是办公产物。
    # 先排除实体对象词，避免“文档/表格/网站”作为物体描述时抢走 3D 工作流。
    object_cues = ("收纳盒", "支架", "钥匙扣", "挂件", "笔筒", "杯子", "杯",
                   "模型", "零件", "外壳", "盒子", "底座", "夹子", "报告夹",
                   "手机壳", "摆件", "挂饰")
    if any(cue in t for cue in object_cues):
        return ""
    if re.search(r"ppt|演示文稿|幻灯片|slide", t):
        return "make_pptx"
    if re.search(r"网站|官网|网页|落地页|web ?site", t):
        return "make_website"
    if re.search(r"word|docx|文档|报告", t):
        return "make_docx"
    if re.search(r"excel|xlsx|表格|数据表", t):
        return "make_xlsx"
    return ""


def _artifact_outline(name: str, text: str) -> dict:
    """让本地模型补大纲；失败就用 _artifact_plan 的模板。"""
    kind = {"make_pptx": "PPT", "make_website": "网站",
            "make_docx": "Word 文档", "make_xlsx": "Excel 表格"}[name]
    if name == "make_pptx":
        ask = ('输出 JSON：{"title":"...","slides":[{"title":"...","bullets":["...","..."]}]}，'
               '6 页以内，每页 2-4 个要点，中文，不要 Markdown。')
    elif name == "make_website":
        ask = ('输出 JSON：{"title":"...","tagline":"...","sections":[{"heading":"...",'
               '"body":"...","items":["..."]}]}，4-6 个 section，中文，不要 Markdown。')
    elif name == "make_docx":
        ask = '输出 JSON：{"title":"...","paragraphs":[{"heading":"...","paragraphs":["..."]}]}，中文。'
    else:
        ask = '输出 JSON：{"title":"...","sheets":[{"name":"...","rows":[["列1","列2"],["..."]]}]}，中文。'
    try:
        raw = _call_model(f"为这个需求生成{kind}内容：{text}\n{ask}\n只输出 JSON。",
                          timeout=90, json_mode=True)
        try:
            obj = _extract_json(raw)
        except Exception:
            obj = json.loads(raw)
        if isinstance(obj, dict):
            out = {}
            for key in ("title", "subtitle", "tagline", "slides", "sections",
                        "paragraphs", "sheets"):
                if key in obj and obj[key]:
                    out[key] = obj[key]
            if name == "make_pptx" and out.get("slides"):
                return out
            if name == "make_website" and out.get("sections"):
                return out
            if name == "make_docx" and out.get("paragraphs"):
                return out
            if name == "make_xlsx" and out.get("sheets"):
                return out
    except Exception:
        pass
    return {}


def _artifact_plan(name: str, text: str) -> dict:
    title = re.sub(r"(做|生成|写|一份|一个|的|ppt|PPT|演示文稿|幻灯片|网站|官网|网页|文档|报告|表格)",
                   " ", text or "").strip()[:60] or "铸想产物"
    if name == "make_pptx":
        args = {"title": title, "slides": [
            {"title": "背景", "bullets": [text[:120]]},
            {"title": "核心内容", "bullets": ["要点一", "要点二", "要点三"]},
            {"title": "下一步", "bullets": ["确认方向", "补充数据", "开始制作"]},
        ]}
    elif name == "make_website":
        args = {"title": title, "tagline": text[:120],
                "sections": [{"heading": "产品", "body": text[:200],
                              "items": ["本地运行", "对话式生成"]},
                             {"heading": "能力", "body": "出图、建模、Agent 工具"}]}
    elif name == "make_docx":
        args = {"title": title, "paragraphs": [text[:300],
                                               {"heading": "说明", "paragraphs": ["由铸想 Agent 生成"]}]}
    else:
        args = {"title": title, "sheets": [{"name": "Sheet1",
                                            "rows": [["项目", "内容"], ["需求", text[:120]]]}]}
    args.update(_artifact_outline(name, text))
    return {"understanding": [f"生成 {name}"],
            "reply": f"我来生成这个{ {'make_pptx':' PPT','make_website':'网站','make_docx':' Word 文档','make_xlsx':' Excel 表格'}[name] }。",
            "actions": [{"name": name, "args": args}], "thinking": ""}


def _gaussian_intent(text: str):
    """Deterministic routing for local video -> 3D Gaussian requests."""
    t = (text or "").strip()
    low = t.lower()
    if not t or not re.search(r"高斯|3dgs|gaussian|splat", low):
        return None
    path = ""
    m = re.search(r"([A-Za-z]:[\\/][^\"'<>|\n]+?\.(?:mp4|mov|webm|m4v))", t, re.I)
    if m:
        path = m.group(1).strip()
    if path:
        quality = "pro" if re.search(r"超清|最高|pro", low) else ("fine" if re.search(r"精细|高清|fine", low) else "fast")
        mode = "scene" if re.search(r"场景|房间|室内|房间|空间|room|scene|环境", low) else "object"
        dm = re.search(r"(?:时长|片段|截取|取)?\s*(\d+(?:\.\d+)?)\s*秒", t)
        default = 20.0 if mode == "scene" else 6.0
        duration = float(dm.group(1)) if dm else default
        duration = min(60.0, max(8.0, duration)) if mode == "scene" else min(12.0, max(1.0, duration))
        sm = re.search(r"(?:从|起点|开始)\s*(\d+(?:\.\d+)?)\s*秒", t)
        start = max(0.0, min(86400.0, float(sm.group(1)) if sm else 0.0))
        return {"understanding": ["场景转 3D 高斯" if mode=="scene" else "视频转 3D 高斯"],
                "reply": "开始在本机重建场景 3D 高斯（COLMAP + 多帧，较慢）。" if mode=="scene" else "开始在本机重建 3D 高斯。",
                "actions": [{"name": "gaussian_rebuild",
                             "args": {"path": path, "start": start, "duration": duration, "quality": quality, "mode": mode}}]}
    if re.search(r"列表|历史|记录|作品|有哪些|结果|看看|最近", low):
        return {"understanding": ["3D 高斯结果"], "reply": "查看本机 3D 高斯结果。",
                "actions": [{"name": "gaussian_list", "args": {}}]}
    return {"understanding": ["视频转 3D 高斯"], "reply": "给我本机视频路径（MP4/MOV/WebM）即可转 3D 高斯；也可以说“看看高斯作品”。",
            "actions": [{"name": "gaussian_list", "args": {}}]}


def _local_tools_intent(text: str):
    """Deterministic routing for explicit local-enhancement (PC/web/doc) requests.

    2B often ignores extra tools; explicit verbs must still execute.
    """
    t = (text or "").strip()
    low = t.lower()
    if not t:
        return None
    if re.search(r"本机增强|本机能力|本机工具|本地工具|本地能力|能操作本机|agent\s*pro|agentpro", low) and re.search(r"能力|能做什么|集成|工具|状态|看看", low):
        return {"understanding": ["本机增强能力"], "reply": "查看内置本机增强能力。",
                "actions": [{"name": "local_status", "args": {}}]}
    if re.search(r"技能列表|有哪些技能|看看技能|列出技能", low):
        return {"understanding": ["技能"], "reply": "列出可用技能。",
                "actions": [{"name": "skill_list", "args": {}}]}
    m = re.search(r"(?:读一下|读取|打开|看看|看下|总结|翻译)\s*[《「\"']?([^\"'《》<>|]+?\.(?:docx|pptx|xlsx|pdf))", t, re.I)
    m2 = re.search(r"([A-Za-z]:[\\/][^\"'<>|]+?\.(?:docx|pptx|xlsx|pdf))", t, re.I)
    path = (m2.group(1) if m2 else (m.group(1) if m else ""))
    if path:
        ext = Path(path).suffix.lower()
        tool = {".docx": "read_docx", ".pptx": "read_pptx", ".xlsx": "read_xlsx", ".pdf": "read_pdf"}[ext]
        return {"understanding": ["读取文档"], "reply": f"读取 {Path(path).name}。",
                "actions": [{"name": tool, "args": {"path": path}}]}
    url = re.search(r"https?://[^\s<>\"']+", t)
    if url and re.search(r"抓取|抓一下|打开网页|读取网页|fetch", low):
        return {"understanding": ["网页抓取"], "reply": "抓取网页正文。",
                "actions": [{"name": "web_fetch", "args": {"url": url.group(0)}}]}
    if re.search(r"截个屏|截屏|截图|screenshot", low):
        return {"understanding": ["屏幕截图"], "reply": "截取当前屏幕。",
                "actions": [{"name": "pc_screenshot", "args": {}}]}
    if re.search(r"哪些应用|什么应用|运行中的应用|开着.*应用|进程列表", low):
        return {"understanding": ["运行应用"], "reply": "查看当前运行的应用。",
                "actions": [{"name": "pc_apps", "args": {}}]}
    if (re.search(r"(?:列出|列一下|看看|看下|查看).{0,8}(?:桌面|下载|文档|文件夹|目录|文件)", low)
            or re.search(r"(?:桌面|下载|文档|文件夹|目录|文件).{0,8}(?:列出|列一下|看看|看下|查看)", low)):
        if "桌面" in low:
            p = str(Path.home() / "Desktop")
        elif "下载" in low:
            p = str(Path.home() / "Downloads")
        elif "文档" in low:
            p = str(Path.home() / "Documents")
        else:
            p = str(Path.home())
        return {"understanding": ["本机文件"], "reply": f"列出 {p}。",
                "actions": [{"name": "pc_list", "args": {"path": p}}]}
    if re.search(r"搜索网页|搜一下|搜索一下|联网搜|查一下.*网页|web\s*search", low):
        q = re.sub(r"^(?:请|帮我|麻烦)?\s*(?:搜索网页|搜索一下|搜一下|联网搜|查一下|web\s*search)\s*[:：]?", "", t, flags=re.I).strip()
        if q:
            return {"understanding": ["网页搜索"], "reply": f"搜索：{q[:60]}。",
                    "actions": [{"name": "web_search", "args": {"query": q}}]}
    if re.search(r"记住|记一下", t):
        m = re.search(r"(?:记住|记一下)[：:，,\s]*(.+?)(?:[，,；;]\s*(?:我|这是|以后|scope|标签))?$", t)
        val = (m.group(1) if m else "").strip()
        if val and len(val) <= 500:
            return {"understanding": ["长期记忆"], "reply": "记住这条偏好/事实。",
                    "actions": [{"name": "memory_add", "args": {"key": "user.note", "value": val}}]}
    return None


def _forgeform_intent(text: str):
    """铸想本机运维意图：显式说状态/产物/体检/更新/校验时直接确定性路由。

    2B 模型经常忽略工具表、用一段泛泛的自我介绍回答；这些操作必须真执行。
    """
    t = (text or "").strip()
    if not t:
        return None
    # Match an explicit request, not a word embedded in an object's description.
    query = re.sub(r"[\s，。！？?!、,：:]", "", t.lower())
    query = re.sub(r"^(?:请问|请|帮我|麻烦|能否|能不能|给我|我想|我要|现在|可以)+", "", query)
    query = re.sub(r"(?:一下|好吗|可以吗|吧|呢|吗|谢谢)+$", "", query)
    app = r"(?:铸想|forgeform|软件|本机|系统|程序)"
    ask = r"(?:查看|看看|看下|看一下|查一下|检查|查询|显示|告诉我|获取|列出|打开|读取|看)?"
    rules = [
        (rf"(?:{app})?(?:检查更新|检查版本更新|更新检查|有没有新版本|有新版本|检查新版|检查升级|有更新|升级|更新)|(?:检查|更新|升级|检查一下){app}(?:版本|更新)?",
         "forgeform_update", {"action":"check"}, "检查一下铸想更新。"),
        (rf"(?:下载|获取|提供)?(?:{app})?(?:一键)?(?:安装器|安装包)(?:下载|链接|下载链接)?|下载{app}",
         "forgeform_download", {"what":"setup"}, "下载一键安装器。"),
        (rf"(?:做一次|做个|运行|执行|跑一次|给)?(?:{app})?(?:做一次|做个)?(?:体检|自检|环境检查|环境检测|环境体检)|检查(?:{app})?环境",
         "forgeform_doctor", {}, "给铸想做一次环境体检。"),
        (rf"(?:跑一次|运行|执行|开始)?(?:{app})?(?:产品|快速)?(?:校验|验证|回归测试)",
         "forgeform_verify", {"fast":True}, "跑一次铸想产品校验。"),
        (rf"{ask}(?:{app})?(?:我|我的)?(?:最近|历史|已有|全部|所有|刚刚|刚才|当前|之前)?(?:生成的)?(?:产物|作品|输出列表|产物列表|作品列表|生成了什么|输出)(?:有哪些|在哪里|列表)?",
         "forgeform_outputs", {"limit":10}, "列出最近的产物。"),
        (rf"{ask}(?:{app})?(?:当前|现在)?(?:的)?配置(?:摘要|信息)?",
         "forgeform_config", {"action":"get","key":"agent"}, "读取铸想配置摘要。"),
        (rf"{ask}(?:{app})?(?:现在|当前|运行中)?(?:的)?(?:什么|啥)(?:运行状态|状态)|{ask}(?:{app})?(?:现在|当前|运行中)?(?:的)?(?:运行状态|状态|版本|版本号|端口|磁盘|显卡|运行情况)(?:如何|怎么样|是多少|信息)?",
         "forgeform_status", {}, "查看铸想本机状态。"),
    ]
    for pattern, name, args, reply in rules:
        if re.fullmatch(pattern, query):
            return {"understanding": ["铸想本机运维", f"命中：{name}"],
                    "reply": reply, "actions": [{"name": name, "args": args}]}
    return None


def plan(user_text: str, state: dict, timeout: int = 75) -> Optional[dict]:
    """让 LLM 决定这一轮要做什么。返回 {understanding, reply, actions} 或 None（走兜底）"""
    if not (user_text or "").strip():
        return None
    _ff = _forgeform_intent(user_text)
    if _ff:
        return _ff
    _gs = _gaussian_intent(user_text)
    if _gs:
        return _gs
    _ap = _local_tools_intent(user_text)
    if _ap:
        return _ap
    _artifact = _artifact_intent(user_text)
    if _artifact:
        return _artifact_plan(_artifact, user_text)
    from . import gpu_state
    if gpu_state.is_generating():
        return {
            "understanding": ["ComfyUI 正在出图/建模，显存被占满"],
            "reply": "正在生成图片/模型，对话暂不可用；这一轮结束后再聊。",
            "actions": [{"name": "answer", "args": {}}],
        }
    timeout = _cold_start_timeout(timeout)
    prompt = _build_plan_prompt(user_text, state)
    # 解析失败就带着更严厉的约束重试一次（实测偶发失败会静默退回关键词路径，
    # 那一轮就变成"机器味"的确认，用户感受就是变笨）
    obj = None
    for attempt in (1, 2):
        ask = prompt if attempt == 1 else (
            prompt + "\n\n（上一次的输出不是合法 JSON。这次**只**输出那一个 JSON 对象，"
                     "不要思考过程、不要解释、不要代码围栏。）")
        try:
            raw = _call_model(ask, timeout=timeout, json_schema=PLAN_SCHEMA)
        except Exception as e:
            print(f"[agent] 规划调用失败: {e!r}")
            return None
        obj = _extract_json(raw)
        if obj:
            break
        print(f"[agent] 第 {attempt} 次 JSON 解析失败"
              f"{'，重试' if attempt == 1 else '，回退关键词'}。原始输出: {(raw or '')[:160]!r}")
    if not obj:
        return None
    return _finalize_plan(obj, user_text, state)


# ── 流式版：边生成边把 reply 吐给界面（2026-09-22）────────────────────
_REPLY_MARK = re.compile(r'"reply"\s*:\s*"')
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/"}


def partial_reply(acc: str) -> str:
    """从**还没写完**的 JSON 里把 reply 字段的内容抠出来（流式展示用）。

    JSON 是增量到达的，所以只能逐字符扫描：遇到反斜杠要等下一个字符到齐才能确定
    转义（否则会显示成 \\n），遇到未转义的引号说明 reply 已结束。
    """
    m = _REPLY_MARK.search(acc or "")
    if not m:
        return ""
    rest = acc[m.end():]
    out, i = [], 0
    while i < len(rest):
        ch = rest[i]
        if ch == "\\":
            if i + 1 >= len(rest):
                break                    # 转义序列还没到齐，先不显示
            if rest[i + 1] == 'u':
                if i + 6 > len(rest):
                    break
                code = rest[i + 2:i + 6]
                if not re.fullmatch(r'[0-9a-fA-F]{4}', code):
                    break
                value = int(code, 16)
                if 0xD800 <= value <= 0xDBFF:
                    if i + 12 > len(rest):
                        break
                    low = rest[i + 6:i + 12]
                    if not re.fullmatch(r'\\u[0-9a-fA-F]{4}', low):
                        break
                    low_value = int(low[2:], 16)
                    if not 0xDC00 <= low_value <= 0xDFFF:
                        break
                    out.append(chr(0x10000 + ((value - 0xD800) << 10) + low_value - 0xDC00))
                    i += 12
                    continue
                if 0xDC00 <= value <= 0xDFFF:
                    break
                out.append(chr(value))
                i += 6
                continue
            out.append(_ESCAPES.get(rest[i + 1], rest[i + 1]))
            i += 2
            continue
        if ch == '"':
            break                        # reply 结束
        out.append(ch)
        i += 1
    return "".join(out).strip()


def plan_stream(user_text: str, state: dict, timeout: int = 180):
    """流式规划：逐块 yield 进度，最后 yield {"plan": ...}。

    yield 的形状：
      {"reply": <累积正文>, "thinking_chars": N}   —— 生成过程中不断更新
      {"plan": {...} | None}                        —— 最后一个（终止）
    """
    if not (user_text or "").strip():
        yield {"plan": None}
        return
    _ff = _forgeform_intent(user_text)
    if _ff:
        yield {"plan": _ff}
        return
    _gs = _gaussian_intent(user_text)
    if _gs:
        yield {"plan": _gs}
        return
    _ap = _local_tools_intent(user_text)
    if _ap:
        yield {"plan": _ap}
        return
    _artifact = _artifact_intent(user_text)
    if _artifact:
        yield {"plan": _artifact_plan(_artifact, user_text)}
        return
    from . import gpu_state
    if gpu_state.is_generating():
        msg = "正在生成图片/模型，对话暂不可用；这一轮结束后再聊。"
        yield {"reply": msg, "thinking_chars": 0}
        yield {"plan": {"understanding": ["ComfyUI 正在出图/建模，显存被占满"],
                        "reply": msg,
                        "actions": [{"name": "answer", "args": {}}]}}
        return
    timeout = _cold_start_timeout(timeout)      # 冷启动先热身（界面走的就是这条流式路径）
    prompt = _build_plan_prompt(user_text, state)
    acc, status = "", {}
    try:
        for chunk in _stream_model(prompt, timeout=timeout, status=status, json_schema=PLAN_SCHEMA):
            acc = chunk
            yield {"reply": partial_reply(acc), "thinking_chars": status.get("thinking", 0)}
    except Exception as e:
        print(f"[agent] 流式规划失败: {e!r}")
    # Never reuse a previous turn's reasoning when this response has none.
    describer.LAST_THINKING = status.get("_thinking_text", "") or ""
    obj = _extract_json(acc)
    if not obj:
        print(f"[agent] 流式输出无合法 JSON，回退非流式重试。原文: {(acc or '')[:160]!r}")
        yield {"plan": plan(user_text, state, timeout=timeout)}     # 交给带重试的非流式版
        return
    finalized = _finalize_plan(obj, user_text, state)
    if finalized is None:
        print("[agent] 流式 JSON 缺少回复和动作，回退非流式重试。")
        finalized = plan(user_text, state, timeout=timeout)
    yield {"plan": finalized}

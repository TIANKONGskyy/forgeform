# -*- coding: utf-8 -*-
"""提示词扩写：加"解剖约束"与反向提示词（2026-12-02）。

用户反馈：高质量档出的狐狸**有三只脚**。
根因有两层：
1. 正向提示词只写了 "cartoon fox character"，没约束肢体数量；
2. 反向提示词一直是空串（`stages.image.default_negative` 没配），
   而 Z-Image 的 KSampler cfg=1.0 —— **数学上忽略 negative**，光加负向没用。

所以这里两头都做：
- 正向：识别"角色/动物"类主体，追加肢体约束（两条腿两条胳膊 / 四条腿）
- 反向：给一份通用负向（多肢、畸形、重复、文字水印…），
  对 SDXL / FLUX dev 这类 cfg>1 的模型立刻生效
"""
from __future__ import annotations

import re

# 角色类（两条腿两条胳膊）
_BIPED = re.compile(
    r"人物|角色|卡通|动漫|公仔|手办|娃娃|女孩|男孩|少女|少年|机器人|机甲|"
    r"狐狸|猫|狗|熊|兔|熊猫|老虎|狮子|老鼠|猴子|企鹅|鸭|青蛙|恐龙|"
    r"character|cartoon|mascot|fox|cat|dog|bear|rabbit|panda|robot|"
    r"person|human|girl|boy|figure|toy",
    re.I,
)
# 四足动物（明确四条腿）
_QUADRUPED = re.compile(r"狐狸|猫|狗|熊|兔|熊猫|老虎|狮子|马|牛|羊|鹿|狼|"
                        r"fox|cat|dog|bear|rabbit|panda|tiger|lion|horse|wolf", re.I)
# 明显是机械/物件的不加肢体约束
_NOT_CHARACTER = re.compile(r"支架|笔筒|花瓶|盒子|外壳|零件|齿轮|螺丝|夹具|"
                            r"bracket|\bstand\b|holder|vase|box|case|gear", re.I)

DEFAULT_NEGATIVE = (
    "extra limbs, three legs, extra legs, extra arms, extra fingers, extra toes, "
    "deformed anatomy, mutated, disconnected limbs, fused legs, duplicate body parts, "
    "multiple heads, malformed paws, missing limbs, "
    "multiple objects, cropped, cut off, text, watermark, signature, logo, "
    "blurry, low quality, jpeg artifacts, flat shading"
)

_BIPED_CLAUSE = ("full body, standing upright, exactly two arms and two legs, "
                 "two feet on the ground, symmetrical anatomy")
_QUAD_CLAUSE = "full body, four legs, quadruped anatomy, all paws visible"


# Standing or cartoon animals can still have four legs. Only override the
# animal's normal anatomy when the user explicitly asks for a bipedal figure.
_UPRIGHT = re.compile(
    r"直立|人形|拟人|双足|两(?:条)?(?:腿|脚)站|"
    r"anthropomorphic|humanoid|bipedal|upright|standing on (?:two|hind) legs",
    re.I,
)


def anatomy_clause(text: str) -> str:
    """按主体类型给一句肢体约束；不是角色/动物就返回空串。

    优先级：明确的拟人/双足动物 → 两条腿；否则四足动物 → 四条腿。
    （2026-12-02：狐狸这类既可能是四足也可能拟人，先看用户的措辞。）
    """
    t = text or ""
    # 2026-12-06：站立/拟人的动物是两条腿，不能被“四足动物”规则抢掉
    if re.search(r"拟人|双足|biped|两条腿|两腿|直立", t):
        return "two arms and two legs, biped anatomy"
    # 只有“站立”且主体像人才算两足；猫/狗站着仍是四足
    if re.search(r"站立|站着", t) and re.search(r"狐狸|人|角色|机器人|战士|骑士", t):
        return "two arms and two legs, biped anatomy"
    t = text or ""
    if _NOT_CHARACTER.search(t):
        return ""
    # 2026-12-05 修：原单字"马/牛/羊"会把"马克杯/牛仔/羊绒"误判成四足动物。
    #   改成只在"单独成词"或带量词时才算动物。
    if _false_animal_hit(t):
        return ""
    if _UPRIGHT.search(t):
        return _BIPED_CLAUSE
    if _QUADRUPED.search(t):
        return _QUAD_CLAUSE
    if _BIPED.search(t):
        return _BIPED_CLAUSE
    return ""


# 单字动物名容易被商品词误伤："马克杯"、"牛仔"、"羊绒"、"牛油"、"马车"
_FALSE_ANIMAL = re.compile(
    r"马(克杯|桶|赛|车|达|力|甲|戏)|"
    r"牛(仔|油|排|肉|奶|皮|角)|"
    r"羊(绒|毛|肉|奶|羔被)|"
    r"鹿(角|茸)|狼(牙|毫)|虎(头|牙)",
    re.I,
)


def _false_animal_hit(text: str) -> bool:
    """文本里的动物单字是不是"商品词的一部分"，才导致误判。

    规则：如果命中了会被误伤的复合词，并且把复合词抹掉后**不再有任何**
    动物名，说明"动物"是假阳性 → 返回 True（调用方应跳过肢体约束）。
    """
    t = text or ""
    if not _FALSE_ANIMAL.search(t):
        return False          # 没有误伤风险
    cleaned = _FALSE_ANIMAL.sub("", t)
    # 抹掉复合词后还剩动物名？那就是真动物（例如"马形摆件配马克杯"）
    return not (_QUADRUPED.search(cleaned) or _BIPED.search(cleaned))


def negative_for(text: str) -> str:
    """通用负向 + 角色类追加（避免多肢）。

    2026-12-05 扩（#61）：负向词不能和用户要求打架。
      · 用户要"两只猫" → 去掉 multiple objects
      · 要"三头 / 三条腿" → 去掉对应的 multiple heads / three legs
      · 用户明说"不要翅膀" → 把 wings 加进负向
    """
    base = DEFAULT_NEGATIVE
    t = text or ""

    def _drop(fragment: str) -> None:
        nonlocal base
        base = ", ".join(p.strip() for p in base.split(",")
                         if p.strip() and fragment not in p)

    if requests_multiple_subjects(t):
        _drop("multiple objects")
    if re.search(r"三头|三个头|3\s*heads?", t, re.I):
        _drop("multiple heads")
    if re.search(r"三条腿|四条腿|六条腿|3\s*legs?", t, re.I):
        _drop("three legs")
        _drop("extra legs")
    for zh_word, en_word in (("翅膀", "wings"), ("尾巴", "tail")):
        if re.search(r"(?:不要|别|无|去掉|没有)\s*" + zh_word, t):
            base += ", " + en_word
    if anatomy_clause(t):
        base += ", extra feet, three feet, five legs, asymmetric legs"
    return base


def offline_enhance(prompt: str) -> dict:
    """规则扩写：返回 {'image', 'three_d', 'negative'}。"""
    p = (prompt or "").strip()
    if not p:
        return {"image": "", "three_d": "", "negative": ""}

    anat = anatomy_clause(p)
    anat_zh = f"，{anat}" if anat else ""
    visual = visual_reference_prompt(p)
    subjects = "完整主体" if requests_multiple_subjects(p) else "single object"
    image = f"{visual}，{subjects}{anat_zh}，纯白背景，主体居中完整"
    # Geometry and manufacturing requirements remain available separately;
    # never assert invented thickness or a base.
    three = p
    return {"image": image, "three_d": three, "negative": negative_for(p)}


# 2026-12-07 用户要求：尺寸、材质、表面处理、打印要求**只保留输出**（界面显示、
# 项目参数），不进入提示词输入 —— 它们对建模几乎没帮助，反而让模型把
# "不锈钢/哑光/120mm" 理解成外观，导致造型跑偏。
_NON_VISUAL_WORDS = (
    # 尺寸 / 规格
    "毫米", "厘米", "公分", "英寸", "mm", "cm", "kg", "千克", "公斤", "克重",
    "尺寸", "直径", "半径", "长宽高", "厚度", "大小", "规格", "高度", "宽度", "长度",
    # 打印 / 工艺
    "3d打印", "3D打印", "光固化", "可打印", "打印件", "打印", "fdm", "FDM",
    "支撑", "填充率", "填充密度", "层高", "公差", "拼装", "分件",
    # 表面处理
    "哑光", "磨砂", "亮面", "高光", "抛光", "喷砂", "拉丝", "电镀", "镀金",
    "镀铬", "喷漆", "上色", "着色", "阳极氧化", "烤漆", "做旧",
    # 材质
    "不锈钢", "铝合金", "合金", "黄铜", "铝", "铜", "钛", "树脂", "光敏树脂",
    "亚克力", "尼龙", "硅胶", "橡胶", "木质", "木头", "木纹",
    "pla", "PLA", "abs", "ABS", "petg", "PETG", "tpu", "TPU",
    # 去了词之后剩下的空壳
    "表面", "质感", "材质", "材料", "处理", "工艺", "效果", "适合", "可以", "用于", "要求",
    "需要", "建议", "可选", "进行", "采用", "使用",
)

# 只匹配"带单位的尺寸"，不带单位的光数字不动（否则 "3个孔" 会被吃成 "个孔"）。
_SIZE_TOKEN_RE = re.compile(
    r"\d+(?:\.\d+)?(?:\s*[×xX*]\s*\d+(?:\.\d+)?){0,2}\s*"
    r"(?:mm|cm|毫米|厘米|公分|英寸|寸|kg|千克|公斤|克重)", re.I)
_SPLIT_RE = re.compile(r"[，,。；;、/]+")


def strip_non_visual(text: str) -> str:
    """去掉尺寸/材质/工艺/打印要求（按分句处理，保住主体）。

    做法：先按标点切句；每句去掉这些词；去完如果**只剩 1 个汉字**（比如
    "高 120mm" 去完只剩"高"、"哑光表面" 去完只剩空），整句丢弃；否则保留。
    这样 "不锈钢猫咪摆件" 会变成 "猫咪摆件"（主体保住），
    而 "哑光表面，高 120mm" 两句会被整体丢掉。
    """
    t = (text or "").strip()
    if not t:
        return ""
    kept = []
    for clause in _SPLIT_RE.split(t):
        c = clause.strip()
        if not c:
            continue
        had_size = bool(_SIZE_TOKEN_RE.search(c))
        c = _SIZE_TOKEN_RE.sub("", c)
        for w in _NON_VISUAL_WORDS:
            if w in c:
                c = c.replace(w, "")
        c = re.sub(r"[（(]\s*[)）]", "", c)
        # 只压缩空白，不能整段删空格 —— 英文 "a ceramic cup" 会被粘成一个词
        c = re.sub(r"\s+", " ", c).strip(" 的了为是和与及")
        if not c:
            continue
        if had_size and not re.search(r"[\u4e00-\u9fa5]", c) and len(c.split()) <= 1:
            # "80mm high" 去掉尺寸后只剩 "high"，这种残句丢掉
            continue
        if len(re.findall(r"[\u4e00-\u9fa5A-Za-z]", c)) >= 2:
            kept.append(c)
    if not kept:
        return ""
    sep = "，" if any(re.search(r"[\u4e00-\u9fa5]", k) for k in kept) else ", "
    return sep.join(kept)


def visual_reference_prompt(text: str) -> str:
    """Remove absolute print settings, without changing the saved requirement.

    Counts, relative proportions, visible colours and explicitly described
    appearance remain in the prompt. Exact dimensions stay in project state
    for export; a diffusion model cannot enforce real-world millimetres.
    """
    original = str(text or '').strip()
    if not original:
        return ''
    # A dimension explicitly requested as visible lettering is part of the
    # subject, not a manufacturing setting. Keep the instruction intact.
    if re.search(r'(?:写着|写上|刻着|刻上|印着|印上|文字|标注|\b(?:text|label|lettering|engrave|write)\b)', original, re.I):
        return original
    out = original
    unit = r'(?:毫米|厘米|mm|cm)(?![A-Za-z])'
    num = r'\d+(?:\.\d+)?'
    # Print-process clauses are not visual material instructions.
    out = re.sub(r'(?:使用|采用|用)\s*(?:PLA|PETG|ABS|ASA|尼龙|树脂)\s*(?:材料)?\s*(?:进行)?(?:3D)?打印', '', out, flags=re.I)
    out = re.sub(r'(?:打印材料|打印材质)\s*[:：为]?\s*(?:PLA|PETG|ABS|ASA|尼龙|树脂)', '', out, flags=re.I)
    out = re.sub(r'(?:打印温度|喷嘴温度|热床温度|层高|填充率|填充密度)\s*[:：为]?\s*\d+(?:\.\d+)?\s*(?:毫米|mm|°[CF]?|摄氏度|%|％)?', '', out, flags=re.I)
    out = re.sub(r'\bprint(?:ing)?\s+material\s*[:=]?\s*(?:PLA|PETG|ABS|ASA|nylon|resin)\b', '', out, flags=re.I)
    out = re.sub(r'\b(?:print(?:ing)?\s+(?:temperature|speed)|layer\s+height|infill(?:\s+density)?)\s*[:=]?\s*\d+(?:\.\d+)?\s*(?:mm|°[CF]?|%)?', '', out, flags=re.I)
    # A 3-axis physical size conveys no directly enforceable pixel size. Keep
    # explicit ratios such as "twice as tall" and structural counts untouched.
    out = re.sub(rf'{num}\s*(?:[×xX*]\s*{num}\s*){{1,2}}{unit}', '', out, flags=re.I)
    out = re.sub(rf'(?:成品(?:最大)?尺寸|打印尺寸|总尺寸|整体尺寸|直径|半径|高度|宽度|长度|尺寸)\s*(?:约|为|是|[:：])?\s*{num}\s*{unit}', '', out, flags=re.I)
    out = re.sub(rf'\b(?:diameter|radius|height|width|length|size)\s*(?:of|is|:)?\s*{num}\s*{unit}', '', out, flags=re.I)
    out = re.sub(rf'{num}\s*{unit}\s*(?:tall|wide|high|long)\b', '', out, flags=re.I)
    out = re.sub(rf'(?<![A-Za-z0-9]){num}\s*{unit}', '', out, flags=re.I)
    out = re.sub(r'\s*([，,。；;])\s*(?:[，,。；;]\s*)+', r'\1 ', out)
    out = re.sub(r'\s{2,}', ' ', out).strip(' ，,。；;')
    # 2026-12-07：材质/表面处理/残余尺寸按分句再清一遍（原文仍留在项目里）
    cleaned = strip_non_visual(out)
    return cleaned or out or original


def enhance_with_fallback(prompt: str, llm_fn=None) -> tuple[dict, str]:
    """先试 LLM，没有再走规则。返回 (sections, 用了哪种方式)。"""
    if llm_fn is not None:
        try:
            out = llm_fn(prompt)
            if out and str(out).strip() and str(out).strip() != prompt.strip():
                text = str(out)
                # LLM 可能忘了肢体约束 —— 缺就补上，避免又出三条腿
                if anatomy_clause(prompt) and "two legs" not in text.lower() \
                        and "four legs" not in text.lower():
                    text = f"{text.strip().rstrip('.')}, {anatomy_clause(prompt)}."
                return {"image": text, "three_d": text,
                        "negative": negative_for(prompt)}, "llm"
        except Exception:
            pass
    return offline_enhance(prompt), "offline"


def extract_size_mm(text: str) -> float | None:
    """从文本里抽尺寸，统一成毫米；抽不到返回 None。"""
    m = _SIZE_RE.search(text or "")
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    return val * 10 if unit in ("cm", "厘米") else val


# ── 2026-12-05 补：conversation.py L1357 引用了下面两个函数，
#    但 3.47.27 的更新包没带上本文件的这版，导致点"生成图片"直接 ImportError。
#    这里按同一套"规则识别"风格补齐，行为与 anatomy_clause 一致：
#    只做**增补**，不删除用户原话。

# 明确表示"多主体"的措辞（英文 + 中文）
_MULTI = re.compile(
    r"一组|一套|一对|多个|两个|三个|几个|若干|系列|"
    r"一组|配套|组合|"                                # 中文：组合类
    r"双手|双脚|四足|六足|八足|多足|"                  # 中文：本身就是复数结构
    r"\b(two|three|four|five|six|several|multiple|many|pair|set of|series|"
    r"kit|collection|family|team)\b|"
    r"(?:\d+)\s*(?:个|只|件|套|组)",                   # 中文数字量词
    re.I,
)

# 主体结构关键词 → 该主体应当"看得出来"的英文结构描述
# 键是正则，值是要追加的英文短语（写进正向提示词）
_STRUCTURE_HINTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"猫|cat|kitten", re.I),
     "clearly defined pointed ears, round eyes, whiskers, curved tail"),
    (re.compile(r"狗|dog|puppy", re.I),
     "clearly defined floppy ears, snout, four legs, curved tail"),
    (re.compile(r"狐狸|fox", re.I),
     "clearly defined pointed ears, pointed snout, four legs, bushy tail"),
    (re.compile(r"熊|bear|panda|熊猫", re.I),
     "clearly defined round ears, snout, four legs, compact body"),
    (re.compile(r"兔|rabbit|bunny", re.I),
     "clearly defined long ears, round eyes, four legs, short tail"),
    (re.compile(r"鸟|鸟巢|bird|eagle|owl|duck|鸭|鸡|企鹅|penguin", re.I),
     "clearly defined beak, wings, tail feathers, two legs"),
    (re.compile(r"人物|角色|人形|机甲|机器人|robot|character|humanoid", re.I),
     "clearly defined head, arms, legs, upright posture"),
    (re.compile(r"齿轮|gear|cog", re.I),
     "clearly defined gear teeth, central bore, uniform thickness"),
    (re.compile(r"杯|mug|cup|马克杯", re.I),
     "clearly defined cylindrical body, handle, rim, flat base"),
    (re.compile(r"笔筒|笔架|pen\s*holder|bracket|支架|stand", re.I),
     "clearly defined structural ribs, flat base, stable geometry"),
    (re.compile(r"灯|lamp|nightlight|夜灯", re.I),
     "clearly defined shade, base, switch, warm emissive surface"),
]

# 泛用兜底：说不出具体结构时，至少要求"轮廓可辨"
_GENERIC_STRUCTURE = "clear silhouette, well-defined recognizable shape, distinct parts"


def requests_multiple_subjects(text: str) -> bool:
    """用户是不是在要"多个主体"。

    force_single 逻辑要反过来用它：
      · 返回 True  → 不要强加 "single object"
      · 返回 False → 可以安全地强制单主体

    只认明确的复数/组合措辞，避免把"一只猫"误判成多主体。
    """
    t = (text or "").strip()
    if not t:
        return False
    if _MULTI.search(t):
        return True
    # 2026-12-05 补：中文数量词 >= 2 才算法多主体
    #   （"一个/一只/一件/一套"是单数，不能算）
    m = re.search(r"([二两三四五六七八九十\d]+)\s*(?:个|只|件|套|组|对|条)", t)
    if m:
        n = m.group(1)
        if n in ("二", "两", "三", "四", "五", "六", "七", "八", "九", "十"):
            return True
        if n.isdigit() and int(n) >= 2:
            return True
    return False


def _recognizable_structure_core(text: str) -> str:
    """给一句"结构可辨"的英文提示词片段。

    为什么需要：宇凯 2026-12-05 反馈「简洁造型」被扩写成
    sleek/minimalist/clean lines，模型理解为"不要细节"，
    结果出的是抽象曲面，认不出主体。

    这里反过来——**直接描述主体应当看得出来的结构**，
    而不是堆"简洁/流畅/干净"这类抽象形容词。
    认不出主体就返回一句泛用的"轮廓清晰"。
    """
    t = (text or "").strip()
    if not t:
        return ""
    hits = [phrase for pat, phrase in _STRUCTURE_HINTS if pat.search(t)]
    if hits:
        # 去重但保持出现顺序
        seen: set[str] = set()
        picked: list[str] = []
        for h in hits:
            if h not in seen:
                seen.add(h)
                picked.append(h)
        return ", ".join(picked)
    return _GENERIC_STRUCTURE


_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)", re.I)


# 保证猫类带 "cat ears"，且用户明确排除的部件不会被添加。
def recognizable_structure(text: str) -> str:
    out = _recognizable_structure_core(text)
    t = text or ""
    if re.search(r"\u732b|cat", t, re.I) and "cat ears" not in out:
        out = ("cat ears, " + out).strip(", ")
    exclusions = (
        (r'(?:不要|没有|无|去掉|不带)\s*(?:尾巴|尾)|(?:no|without)\s+(?:a\s+)?tail', r'tail'),
        (r'(?:不要|没有|无|去掉|不带)\s*(?:把手|手柄|杯柄)|(?:no|without)\s+(?:a\s+)?handle', r'handle'),
        (r'(?:不要|没有|无|去掉|不带)\s*(?:底座|底板)|(?:no|without)\s+(?:a\s+)?base', r'base'),
        (r'(?:不要|没有|无|去掉|不带)\s*(?:翅膀|翅)|(?:no|without)\s+(?:a\s+)?wings?', r'wing'),
        (r'(?:不要|没有|无|去掉|不带)\s*(?:腿|四肢|脚)|(?:no|without)\s+(?:any\s+)?legs?', r'legs?|paws?|feet'),
        (r'(?:不要|没有|无|去掉|不带)\s*(?:耳朵|耳)|(?:no|without)\s+(?:any\s+)?ears?', r'ears?'),
    )
    for expression, feature in exclusions:
        if re.search(expression, t, re.I):
            out = ', '.join(x.strip() for x in out.split(',') if not re.search(feature, x, re.I))
    return out

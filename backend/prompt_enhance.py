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
                            r"bracket|stand|holder|vase|box|case|gear", re.I)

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


_UPRIGHT = re.compile(r"站立|直立|人形|拟人|卡通|人物|character|cartoon|upright|standing|humanoid", re.I)


def anatomy_clause(text: str) -> str:
    """按主体类型给一句肢体约束；不是角色/动物就返回空串。

    优先级：明确的"站立/拟人/卡通人物" → 两条腿；否则四足动物 → 四条腿。
    （2026-12-02：狐狸这类既可能是四足也可能拟人，先看用户的措辞。）
    """
    t = text or ""
    if _NOT_CHARACTER.search(t):
        return ""
    if _UPRIGHT.search(t):
        return _BIPED_CLAUSE
    if _QUADRUPED.search(t):
        return _QUAD_CLAUSE
    if _BIPED.search(t):
        return _BIPED_CLAUSE
    return ""


def negative_for(text: str) -> str:
    """通用负向 + 角色类追加（避免多肢）。"""
    base = DEFAULT_NEGATIVE
    if anatomy_clause(text):
        base += ", extra feet, three feet, five legs, asymmetric legs"
    return base


def offline_enhance(prompt: str) -> dict:
    """规则扩写：返回 {'image', 'three_d', 'negative'}。"""
    p = (prompt or "").strip()
    if not p:
        return {"image": "", "three_d": "", "negative": ""}

    size = extract_size_mm(p)
    size_hint = f"，成品最大尺寸约 {size:.0f}mm" if size else ""
    anat = anatomy_clause(p)
    anat_zh = f"，{anat}" if anat else ""

    image = (f"{p}，single object{anat_zh}，纯白背景，柔和均匀光照，居中构图，"
             f"无文字无水印，产品摄影风格{size_hint}")
    three = (f"{p}。建模要求：单一实体、封闭水密、壁厚不小于 2mm、"
             f"底面平整可直接打印{size_hint}；不要细小镂空和悬空结构")
    return {"image": image, "three_d": three, "negative": negative_for(p)}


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


_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)", re.I)

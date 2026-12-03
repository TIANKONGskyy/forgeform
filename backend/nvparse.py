# -*- coding: utf-8 -*-
"""nvidia-smi 字段解析（2026-12-03 现场沉淀）。

为什么单独一个模块
------------------
`nvidia-smi --format=csv,noheader,nounits` **不保证**给整数：
  · 有的笔记本驱动把温度给成 `74.16`；
  · 部分移动卡 / 受限驱动的 `power.limit` 是 `[N/A]`；
  · 查询多字段时某一列可能是空。
旧代码到处写 `int(x)`，于是：
  · 自检整项消失（`invalid literal for int() with base 10: '74.16'`）；
  · 温度看门狗把"读不出来"当成"很热"→ 每次生成白等 60s，
    最后还打一行"GPU 超过 90°C 且等待降温超时"（其实只有 63°C）。
全部收敛到 `to_int()`：能读就读，读不出来给 default（调用方自己决定是放行还是降级）。
"""
from __future__ import annotations

_MISSING = ("", "N/A", "NA", "NAN", "NONE", "UNKNOWN")


def to_int(value, default=None):
    """把 nvidia-smi / 配置里的数字字段读成 int；读不出来返回 default。"""
    text = str(value if value is not None else "").strip()
    if not text or text.upper().startswith("[") or text.upper() in _MISSING:
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default

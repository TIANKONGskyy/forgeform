# -*- coding: utf-8 -*-
"""星枢运行时：模型目录、显存档本、能力清单。

铸想的后端（ComfyUI / diffusers / hy3dgen）仍负责“怎么跑”，
但“有哪些模型、该选哪档、现在显存归谁”由星枢统一管理。
"""
from .catalog import TIERS, tier_for, scan_models  # noqa: F401
from .vram import budget_gb, snapshot, lease, release  # noqa: F401

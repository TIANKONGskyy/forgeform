# -*- coding: utf-8 -*-
"""回归：对话模型选型不能被「整机内存阈值」锁死在 2B（笔记本 #118）。

现场：笔记本（RTX 3060 Laptop 6 GB / 15.8 GB 内存）上同一句「魔法书」连跑三次，
给出三种计划 —— 只回话 / 直接 generate_3d / set_requirement。弱 2B 是直接诱因之一。

根因（服务端侧）在 `recommend()`：
  1. `if ram_gb < 20: return 2B` —— 按整机内存判，15.8 GB 的机器**永远**选 2B，
     哪怕 6 GB 显存放得下 4B；
  2. 4B 的最低显存写成 8 GB，而 6 GB 卡正好卡在 5（4B 的 `_LLM_CHOICES` 标 6），
     于是「清单说 4B 能装、选型器却给 2B」，两处判据打架；
  3. 体积按参数量估（2.0 / 3.4 / 6.6 GB），和 ollama.com 上的实测
     （1.9 / 4.0 / 7.6 GB）差最多 0.6 GB，6 GB 卡上这 0.6 GB 就是 OOM 与否。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.backends import recommend as r  # noqa: E402


class TestLaptopGetsFourB:
    def test_six_gb_laptop_picks_4b_not_2b(self):
        """笔记本实机：6 GB 显存 / 15.8 GB 内存 → 4B。"""
        name, gb, why = r.pick_llm(6.0, 15.8)
        assert name == "qwen3.5:4b-q4_K_M", (name, gb, why)
        assert gb == pytest.approx(4.0)

    def test_pick_is_consistent_with_choices_fits(self):
        """选中的那一档，在可选清单里必须标 fits=True —— 不许出现
        「选型器给 X，但清单说 X 装不下」（曾经 4B 在 tiers 里要求 8 GB、
        在 choices 里标 6 GB，6 GB 卡上两条判据直接打架）。"""
        for vram, ram in ((6, 15.8), (5, 16), (8, 32), (12, 32), (24, 64), (4, 16)):
            name, _, _ = r.pick_llm(vram, ram)
            row = next(c for c in r.list_llm_choices(vram, ram) if c["model"] == name)
            assert row["fits"], f"{vram}G/{ram}G 选中 {name} 但清单标 fits=False"

    def test_choices_and_tiers_share_min_vram(self):
        """同一模型的「最低显存」只能有一个数。"""
        tiers = {name: need for need, name, _gb, _why in r._LLM_TIERS}
        for name, _gb, need, _why in r._LLM_CHOICES:
            if name in tiers:
                assert tiers[name] == pytest.approx(need), f"{name} 两处最低显存不一致"


class TestSizesMatchOllama:
    """体积必须是 ollama.com 上的实测值，不是按参数量估。"""

    def test_chat_model_sizes_are_measured(self):
        sizes = {c["model"]: c["size_gb"] for c in r.list_llm_choices(24, 64)}
        assert sizes["qwen3.5:2b-q4_K_M"] == pytest.approx(1.9)
        assert sizes["qwen3.5:4b-q4_K_M"] == pytest.approx(4.0)
        assert sizes["qwen3.5:9b-q4_K_M"] == pytest.approx(7.6)


class TestNoRegression:
    def test_big_vram_still_gets_27b(self):
        assert r.pick_llm(24, 64)[0] == "qwen3.8:27b"

    def test_small_ram_needs_small_model(self):
        """内存装不下 4B（4.0 + 8 开销 = 12 GB）时降档，不许硬上 4B。"""
        assert r.pick_llm(6, 11)[0] == "qwen3.5:2b-q4_K_M"
        assert r.pick_llm(6, 9)[0] == "qwen3.5:0.8b"

    def test_no_gpu_falls_back_to_cpu_model(self):
        assert r.pick_llm(0, 32)[0] == "qwen3.5:0.8b"

"""回归：出图模型的横评结论要固化在配置里（2026-12-08）。

本机（V100 32G）三模型横评，同一批提示词、同一白底闸判据、每模型 6 张：

| 模型     | 可用率 | 中位耗时 | sharpness |
|----------|--------|----------|-----------|
| z_image  | 6/6    | 48.9 s   | 192.5     |
| sdxl     | 6/6    | 37.0 s   | 202.1     |
| flux     | 6/6    | 164.0 s  | 19.5 ← 糊 |

结论：
  · 默认用 z_image（结构最准、细节最真）
  · SDXL 作为显存紧张时的选项（只有 6.46 GB 单文件，不需要单独文本编码器）
  · **flux 不再当回退** —— 它比另外两个慢 3-4 倍，细节还明显更糊

这几条钉死，防止以后有人"顺手"把 flux 加回回退链。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))


class TestImageModelChoice:
    def test_default_is_z_image(self):
        assert CFG["stages"]["image"]["default_model"] == "z_image"

    def test_sdxl_available_for_low_vram(self):
        """SDXL 必须是可选项：单文件 6.46 GB，6 GB 机器最现实的升级路径。"""
        sdxl = CFG["models"]["image"].get("sdxl")
        assert sdxl, "config 里缺少 sdxl 条目"
        assert sdxl["checkpoint"].endswith(".safetensors")
        assert sdxl.get("family") == "sdxl", "必须标 family，否则会走错工作流"
        assert sdxl.get("steps", 0) > 0

    def test_flux_is_not_in_fallback_chain(self):
        chain = CFG["stages"]["image"].get("fallback_chain") or []
        assert "flux" not in chain, (
            "flux 横评 164s/张、sharpness 19.5（另两个 192/202），不该当回退")
        assert "z_image" in chain or "sdxl" in chain

    def test_preview_candidates_multi(self):
        """一次出多张：SD 系模型有约 1/3 的图会画错，要让人挑。"""
        n = int(CFG["stages"]["image"].get("preview_candidates") or 1)
        assert 1 <= n <= 9
        assert n >= 2, "实测单张不可靠，默认就该给多张"


class TestSdxlWorkflow:
    def test_sdxl_branch_exists(self):
        """SDXL 是单文件 checkpoint，必须走 CheckpointLoaderSimple 那条链。"""
        from backend import comfy_client
        src = (ROOT / "backend" / "comfy_client.py").read_text(encoding="utf-8")
        assert "_build_sdxl_workflow" in src
        assert "CheckpointLoaderSimple" in src
        assert '("sdxl", "checkpoint", "sd15")' in src or "sdxl" in src

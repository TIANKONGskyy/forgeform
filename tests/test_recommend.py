# -*- coding: utf-8 -*-
"""配置向导的推荐逻辑：给定硬件和已有资产，推荐得对不对。

不探测真机，全部用构造的 Hardware / assets —— 这样 8G 卡、16G 内存的机器也能在测试里跑。
"""
import unittest

import pytest

from backend.backends.recommend import Hardware, build_profiles, pick_default, summarize_assets


def hw(vram, ram=32, disk=200):
    return Hardware(vram_gb=vram, vram_free_gb=vram * 0.9, ram_gb=ram,
                    disk_free_gb=disk, gpu_name=f"fake-{vram}G")


def assets(comfy=False, comfy3d=False, diffusers=False, hy3d=False, chat=False):
    return {"comfyui": comfy, "comfyui_3d": comfy3d, "comfyui_models": ["a"] * 12 if comfy else [],
            "comfyui_reuse_ready": comfy and comfy3d,
            "diffusers": diffusers, "diffusers_models": ["m"] if diffusers else [],
            "hy3dgen": hy3d, "chat": chat}


class ProfileTest(unittest.TestCase):
    def test_reuse_checks_specific_files_and_nodes(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from backend.backends.detect import Framework
        from backend.backends.recommend import inspect_comfy_reuse
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'models'
            for rel in ('diffusion_models/q.safetensors', 'text_encoders/c.safetensors',
                        'vae/v.safetensors', 'checkpoints/tencent/Hunyuan3D-2_1/hunyuan3d-dit-v2-1/model.fp16.ckpt',
                        'checkpoints/tencent/Hunyuan3D-2_1/hunyuan3d-vae-v2-1/model.fp16.ckpt'):
                path = root / rel; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
            cfg = {'models': {'image': {'qwen21_ref': {'checkpoint': 'q.safetensors', 'clip_l': 'c.safetensors', 'vae': 'v.safetensors'}}}}
            fw = [Framework('comfyui', 'ComfyUI', alive=True, url='http://127.0.0.1:8188')]
            nodes = {name: {} for name in ('UNETLoader', 'CLIPLoader', 'VAELoader', 'TextEncodeQwenImage21',
                     '[Comfy3D] Load Hunyuan3D 21 ShapeGen Pipeline', '[Comfy3D] Hunyuan3D 21 ShapeGen', '[Comfy3D] Save 3D Mesh')}
            with patch('backend.backends.detect._get_json', return_value=nodes):
                self.assertTrue(inspect_comfy_reuse(tmp, cfg, fw)[0])
                (root / 'vae/v.safetensors').unlink()
                self.assertFalse(inspect_comfy_reuse(tmp, cfg, fw)[0])

    def test_reuse_is_not_recommended_without_matching_weights(self):
        a = assets(comfy=True, comfy3d=True, chat=True)
        a.update(comfyui_reuse_ready=False, comfyui_reuse_reason='缺少目标权重')
        plans = build_profiles(hw(32, ram=64), a)
        reuse = next(p for p in plans if p.key == 'reuse')
        self.assertFalse(reuse.fits)
        self.assertIn('缺少目标权重', reuse.reason)
        self.assertNotEqual(pick_default(plans).key, 'reuse')

    def test_incomplete_comfy_still_offers_independent_setup(self):
        a = assets(comfy=True, comfy3d=True, chat=True)
        a.update(comfyui_reuse_ready=False, comfyui_reuse_reason='缺少目标权重')
        plans = build_profiles(hw(6, ram=16), a)
        starter = next(p for p in plans if p.key == 'starter')
        assert starter.fits
        assert {d.kind for d in starter.downloads} >= {'framework', 'image', 'mesh'}
        assert pick_default(plans).key == 'starter'

    def test_full_comfy_machine_prefers_zero_download(self):
        """已经有 ComfyUI + 3D-Pack 的机器，第一推荐应该是"零下载"。"""
        ps = build_profiles(hw(32), assets(comfy=True, comfy3d=True, chat=True))
        self.assertEqual(ps[0].key, "reuse")
        self.assertEqual(ps[0].downloads, [])
        self.assertIs(pick_default(ps), ps[0])

    def test_blank_machine_prefers_standard_when_it_fits(self):
        """全空 32 GB 机器应默认标准 FLUX.2 方案，不是较差的 starter。"""
        ps = build_profiles(hw(32, ram=64, disk=200), assets())
        keys = {p.key: p for p in ps}
        self.assertTrue(keys["standard"].fits)
        self.assertTrue(keys["starter"].fits)
        self.assertEqual(pick_default(ps).key, "standard")

    def test_6gb_laptop_falls_back_to_starter(self):
        ps = build_profiles(hw(6, ram=16, disk=100), assets())
        self.assertFalse(next(p for p in ps if p.key == "standard").fits)
        self.assertEqual(pick_default(ps).key, "starter")

    def test_8g_laptop(self):
        """8G 显存 + 16G 内存 + 什么都没有 → 只能走 starter，且标"装不下"。"""
        ps = build_profiles(hw(8, ram=16), assets())
        keys = {p.key: p for p in ps}
        # assets() 全空 = 没有 ComfyUI/diffusers/hy3dgen → 只剩从零开始那套
        self.assertIn("starter", keys)
        self.assertTrue(keys["starter"].fits)
        self.assertTrue(keys["starter"].config_patch["runtime"]["low_memory"])
        self.assertIn("11 GB", keys["starter"].reason)
        self.assertIn("内存", keys["starter"].reason)
        # Keep the higher-resource option visible, but not selectable.
        self.assertIn("standard", keys)
        self.assertFalse(keys["standard"].fits)

    def test_8g_with_32g_ram_is_ok(self):
        ps = build_profiles(hw(8, ram=32), assets())
        keys = {p.key: p for p in ps}
        self.assertTrue(keys["starter"].fits, "8G 显存 + 32G 内存应该可用")

    def test_six_gb_plan_is_experimental_and_sets_safe_runtime(self):
        h = Hardware(vram_gb=6, vram_free_gb=5.4, ram_gb=16, ram_available_gb=11.5,
                     disk_free_gb=200, gpu_name="simulated GPU")
        for a in (assets(), assets(hy3d=True)):
            p = next(p for p in build_profiles(h, a) if p.key in ("starter", "minimal"))
            self.assertTrue(p.fits)
            self.assertIn("实验", p.reason)
            self.assertIn("尚需实机验证", p.reason)
            self.assertEqual(p.config_patch["runtime"], {"low_memory": True, "keep_models": False,
                                                          "max_3d_octree": 192, "max_image_dimension": 512})
            mesh = next(d for d in p.downloads if d.kind == "mesh")
            self.assertEqual(mesh.plugin_id, p.config_patch["stages"]["3d"]["default_model"])
            self.assertTrue(any(d.plugin_id == "pydeps" for d in p.downloads))
            hint = next(hint for hint in p.quant_hints if hint["model"] == "hunyuan_mini")
            self.assertEqual(hint["offload"], "")
            self.assertIn("不支持", hint["why"])

    def test_six_gb_plan_warns_when_running_resources_are_busy(self):
        for available_ram, available_vram, word in ((10, 5.4, "内存"), (12, 4, "显存")):
            h = Hardware(vram_gb=6, vram_free_gb=available_vram, ram_gb=16,
                         ram_available_gb=available_ram, disk_free_gb=200)
            p = next(p for p in build_profiles(h, assets()) if p.key == "starter")
            self.assertTrue(p.fits)
            self.assertIn(word, p.reason)
            self.assertIn("释放", p.reason)

    def test_six_gb_plan_blocks_insufficient_disk_or_hardware(self):
        for vram, ram, disk, word in ((6, 16, 5, "磁盘"), (4, 16, 200, "显存"),
                                      (6, 12, 200, "内存")):
            h = Hardware(vram_gb=vram, vram_free_gb=4, ram_gb=ram,
                         ram_available_gb=8, disk_free_gb=disk)
            p = next(p for p in build_profiles(h, assets()) if p.key == "starter")
            self.assertFalse(p.fits)
            self.assertIn(word, p.reason)

    def test_sd15_download_includes_pipeline_components_and_filters_duplicates(self):
        import re
        for a in (assets(), assets(hy3d=True)):
            plan = next(p for p in build_profiles(hw(6, ram=16), a) if p.key in ("starter", "minimal"))
            dl = next(d for d in plan.downloads if d.plugin_id == "sd15")
            self.assertEqual(dl.size_gb, 5.3)
            for name in ("safety_checker/config.json", "safety_checker/model.safetensors",
                         "feature_extractor/preprocessor_config.json", "unet/diffusion_pytorch_model.safetensors"):
                self.assertTrue(any(re.search(pattern, name) for pattern in dl.include), name)
                self.assertFalse(any(re.search(pattern, name) for pattern in dl.exclude), name)
            for name in ("unet/diffusion_pytorch_model.bin", "model.ckpt",
                         "unet/diffusion_pytorch_model.fp16.safetensors", "non_ema/model.safetensors"):
                self.assertTrue(any(re.search(pattern, name) for pattern in dl.exclude), name)

    def test_direct_mesh_resolves_expected_loader_without_plugin(self):
        from unittest.mock import patch
        from backend.backends.direct import DirectBackend

        for a in (assets(), assets(hy3d=True)):
            plan = next(p for p in build_profiles(hw(6, ram=16), a) if p.key in ("starter", "minimal"))
            direct = DirectBackend.__new__(DirectBackend)
            direct.config = plan.config_patch
            with patch("backend.plugins.spec.resolve", return_value=None):
                key, opts, plugin = direct._resolve("3d", {})
            self.assertEqual(key, "hunyuan_mini")
            self.assertIsNone(plugin)
            self.assertEqual(opts["loader"], "hy3dgen.shapegen.Hunyuan3DDiTFlowMatchingPipeline")
            self.assertEqual(opts["subfolder"], "hunyuan3d-dit-v2-mini")
            download = next(d for d in plan.downloads if d.kind == "mesh")
            self.assertEqual(opts["path"], download.dest)

    def test_starter_includes_llm_and_xingshu(self):
        """什么都没有的机器必须把对话能力算进去 —— 默认星枢，不装 Ollama。"""
        ps = build_profiles(hw(8, ram=32), assets())
        st = next(p for p in ps if p.key == "starter")
        kinds = [d.kind for d in st.downloads]
        self.assertIn("llm", kinds, "必须推荐对话模型")
        self.assertIn("framework", kinds, "没有星枢时必须提示装引擎")
        llm = next(d for d in st.downloads if d.kind == "llm")
        self.assertTrue(llm.command().startswith("python tools/fetch_xingshu.py"), llm.command())
        self.assertFalse(any(d.plugin_id == "ollama" for d in st.downloads), "默认不再装 Ollama")
        self.assertTrue(any(d.plugin_id == "xingshu" for d in st.downloads))
        self.assertTrue(any(d.kind == "image" for d in st.downloads))
        self.assertTrue(any(d.kind == "mesh" for d in st.downloads))

    def test_no_llm_when_chat_exists(self):
        """已经有对话服务时不该再推荐下 LLM。"""
        ps = build_profiles(hw(16, ram=32), assets(chat=True, diffusers=True))
        for p in ps:
            self.assertFalse(any(d.kind == "llm" for d in p.downloads),
                             f"{p.key} 不该带 llm 下载项")

    def test_12g_gets_standard(self):
        ps = build_profiles(hw(12, ram=32), assets())
        keys = {p.key: p for p in ps}
        self.assertIn("standard", keys)
        # Base 4B 的完整 diffusers 权重约 15 GB，32 GB RAM 不满足加载峰值预算。
        self.assertFalse(keys["standard"].fits)
        roomy = {p.key: p for p in build_profiles(hw(24, ram=64), assets())}
        self.assertTrue(roomy['standard'].fits)

    def test_24g_gets_comfy_full(self):
        ps = build_profiles(hw(24, ram=64), assets(comfy=True, comfy3d=True))
        keys = {p.key: p for p in ps}
        self.assertIn("full-comfy", keys)

    def test_no_gpu(self):
        ps = build_profiles(hw(0, ram=16), assets())
        keys = {p.key: p for p in ps}
        self.assertIn("cpu-only", keys)
        self.assertFalse(keys["cpu-only"].fits)

    def test_disk_too_small_blocks_standard(self):
        ps = build_profiles(hw(24, ram=64, disk=20), assets())
        std = next((p for p in ps if p.key == "standard"), None)
        self.assertIsNotNone(std)
        self.assertFalse(std.fits, "磁盘只有 20G，30.6G 的模型不该判可用")

    def test_profiles_have_config_patch(self):
        """每个方案都得给出可执行的 config 片段，不能只告诉用户"你该装啥"。"""
        for p in build_profiles(hw(32, ram=64), assets(comfy=True, comfy3d=True)):
            self.assertTrue(p.config_patch, f"{p.key} 缺 config_patch")
            self.assertIn("backend", p.config_patch)

    def test_download_commands_are_runnable(self):
        """每类下载项给出的命令都要能直接执行。"""
        ps = build_profiles(hw(32, ram=64), assets())
        for p in ps:
            for d in p.downloads:
                cmd = d.command()
                self.assertTrue(cmd, f"{p.key}/{d.repo} 命令为空")
                if d.kind == "llm":
                    self.assertTrue(cmd.startswith("python tools/fetch_xingshu.py"), cmd)
                elif d.kind == "framework":
                    self.assertTrue(len(cmd) > 10, "框架项要给出可操作的提示")
                else:
                    self.assertIn("tools/fetch_model.py", cmd)
                    self.assertIn("--repo", cmd)
                    self.assertIn("--dest", cmd)

    def test_summarize_assets_ignores_dead_comfyui(self):
        """8189 没起、8188 起了 —— 不能因为死实例把能力判没了。"""
        from backend.backends.detect import Framework
        fws = [
            Framework("comfyui", "ComfyUI", alive=True, caps={"image", "mesh"}, models=["x"]),
            Framework("comfyui-8189", "ComfyUI (8189)", alive=False, caps=set()),
        ]
        a = summarize_assets(fws)
        self.assertTrue(a["comfyui"])
        self.assertTrue(a["comfyui_3d"])

    def test_chat_endpoint_without_models_does_not_suppress_install(self):
        from backend.backends.detect import Framework
        fws = [Framework('llama-local', 'llama', alive=True, caps={'text'}, models=[])]
        a = summarize_assets(fws)
        self.assertFalse(a['chat'])
        self.assertTrue(any(d.kind == 'llm' for d in build_profiles(hw(6, ram=16), a)[-1].downloads))


if __name__ == "__main__":
    unittest.main()


def test_ssd_trial_is_available_but_not_automatically_selected():
    from backend.backends.recommend import build_profiles, pick_default
    machine = hw(6, ram=16, disk=100)
    profiles = build_profiles(machine, assets(), model_root='D:/test-models')
    trial = next(p for p in profiles if p.key == 'ssd1b_trial')
    assert trial.fits
    assert trial.image_model == 'ssd1b'
    assert pick_default(profiles).key != 'ssd1b_trial'
    llm = trial.config_patch['models']['llm']
    assert llm['models'][llm['default_model']]['num_ctx'] == 8192
    download = next(d for d in trial.downloads if d.plugin_id == 'ssd1b')
    from tools.fetch_model import _match
    assert _match('unet/diffusion_pytorch_model.fp16.safetensors', download.include, download.exclude)
    assert not _match('unet/diffusion_pytorch_model.safetensors', download.include, download.exclude)


def test_current_chat_choices_are_sized_and_laptop_default_is_conservative():
    from backend.backends.recommend import list_llm_choices, pick_llm
    choices = {c['model']: c for c in list_llm_choices(6, 16)}
    # ★ 2026-12-08（笔记本 #118）：6 GB 显存 / 16 GB 内存的笔记本从 2B 提到 4B。
    #   原来这里断言 2B，正是被 `ram_gb < 20 → 2B` 那条按整机内存判的规则钉死的；
    #   同一句需求连跑三次给出三种计划，弱 2B 是直接诱因。现在按显存选，4B（4.0 GB）进得去。
    assert pick_llm(6, 16)[0] == 'qwen3.5:4b-q4_K_M'
    # 内存装不下 4B（4.0 + 8 开销 = 12 GB）时仍然降档，不许硬上
    assert pick_llm(6, 11)[0] == 'qwen3.5:2b-q4_K_M'
    assert pick_llm(6, 8)[0] == 'qwen3.5:0.8b'
    assert pick_llm(0, 8)[0] == 'qwen3.5:0.8b'
    assert next(c for c in list_llm_choices(0, 8) if c['model'] == 'qwen3.5:0.8b')['fits']
    assert pick_llm(24, 24)[0] != 'qwen3.5:27b-q4_K_M'
    assert pick_llm(24, 48)[0] == 'qwen3.8:27b'
    # 体积用 ollama.com 实测值（4B = 4.0 GB，旧表估 3.4）
    assert choices['qwen3.5:4b-q4_K_M']['size_gb'] == pytest.approx(4.0)
    assert choices['qwen3.5:4b-q4_K_M']['fits']
    assert not choices['qwen3.8:27b']['fits']
    assert 'qwen3.5:0.8b-q4_K_M' not in choices

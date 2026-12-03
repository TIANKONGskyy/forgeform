from backend.model_info import describe, display_name


def test_legacy_klein_label_matches_configured_weights():
    cfg = {"name": "FLUX.2 Klein 9B Q5", "checkpoint": "flux-2-klein-4b.safetensors"}
    label = display_name("flux_klein", cfg)
    assert "4B" in label and "9B" not in label
    assert "flux-2-klein-4b.safetensors" in label
    assert describe("flux_klein", cfg)["params"] == "4B"


def test_legacy_qwen_name_does_not_claim_a_different_version():
    cfg = {"name": "Qwen-Image-2.1 int8", "checkpoint": "qwen_image_fp8_hq.safetensors"}
    label = display_name("qwen21_ref", cfg)
    assert "FP8" in label and "2.1" not in label and "int8" not in label.lower()

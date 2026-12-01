from pathlib import Path
import importlib.util


def _doctor():
    path = Path(__file__).resolve().parents[1] / "tools" / "capability_doctor.py"
    spec = importlib.util.spec_from_file_location("capability_doctor_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rig_check_respects_configured_blender(tmp_path, monkeypatch):
    doctor = _doctor()
    blender = tmp_path / "blender.exe"
    blender.write_bytes(b"stub")
    monkeypatch.setenv("FORGEFORM_BLENDER", str(blender))
    assert doctor.check_rig()["state"] == "ready"


def test_empty_multiview_directory_not_ready(tmp_path, monkeypatch):
    doctor = _doctor()
    monkeypatch.setattr(doctor, "COMFY", tmp_path)
    monkeypatch.setattr(doctor, "_comfy_online", lambda: (True, "local"))
    monkeypatch.setattr(doctor, "_nodes", lambda names: (True, []))
    weights = tmp_path / "custom_nodes/ComfyUI-3D-Pack-main/Checkpoints/Diffusers/tencent/Hunyuan3D-2mv"
    weights.mkdir(parents=True)
    result = doctor.check_multiview()
    assert result["state"] == "partial" and "缺有效" in result["detail"]


def test_first_install_doctor_handles_missing_config(tmp_path, monkeypatch):
    from tools import doctor
    monkeypatch.setattr(doctor, "ROOT", tmp_path)
    for check in (doctor.check_comfy, doctor.check_model_runtime):
        result = check()
        assert not result["ok"]
        assert "配置文件" in result["detail"]

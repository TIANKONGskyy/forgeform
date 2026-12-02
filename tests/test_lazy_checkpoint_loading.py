import sys
import types
from pathlib import Path

import pytest
torch = pytest.importorskip("torch", reason="low-memory runtime dependencies are optional in basic CI")
st = pytest.importorskip("safetensors.torch", reason="safetensors is optional in basic CI")

from backend.backends.lazy_gpu_load import local_checkpoint


def test_local_checkpoint_requires_owned_local_safetensors(tmp_path):
    root = tmp_path / "model"
    weight = root / "mini" / "model.fp16.safetensors"
    weight.parent.mkdir(parents=True)
    st.save_file({"x": torch.tensor([1.25], dtype=torch.float32)}, str(weight))
    assert local_checkpoint(str(root), "mini") == weight
    with pytest.raises(RuntimeError, match="本地 safetensors"):
        local_checkpoint(str(root), "missing")
    with pytest.raises(RuntimeError, match="本地 safetensors"):
        local_checkpoint(str(root), "../outside")


def test_direct_keeps_checkpoint_cpu_and_restores_defaults(tmp_path, monkeypatch):
    from PIL import Image
    from backend.backends import direct
    from backend import runtime_compat

    model = tmp_path / "model"
    checkpoint = model / "mini" / "model.fp16.safetensors"
    checkpoint.parent.mkdir(parents=True)
    st.save_file({"x": torch.tensor([1.0], dtype=torch.float32)}, str(checkpoint))
    image = tmp_path / "image.png"
    Image.new("RGB", (4, 4), "white").save(image)
    original_loader = st.load_file
    original_dtype = torch.get_default_dtype()
    seen, devices = [], []
    fake_module = types.ModuleType("hy3dgen.fake_preimported")
    # hy3dgen may have imported this module before the low-memory call.
    exec("import safetensors.torch\ndef load(path): return safetensors.torch.load_file(path, device='cpu')", fake_module.__dict__)

    class Mesh:
        faces = [0]
        def export(self, path):
            Path(path).write_bytes(b"mesh")

    class Model:
        @classmethod
        def from_pretrained(cls, ref, **kw):
            tensor = fake_module.load(str(checkpoint))["x"]
            seen.append((st.load_file is original_loader, tensor.device.type,
                         tensor.dtype, torch.get_default_dtype()))
            return lambda **kwargs: [Mesh()]

    fake_module.Model = Model
    monkeypatch.setitem(sys.modules, fake_module.__name__, fake_module)
    monkeypatch.setattr(runtime_compat, "legacy_dinov2_mismatch", lambda path: "")
    monkeypatch.setattr(torch, "set_default_device", lambda device: devices.append(str(device)))

    class Keeper:
        def get(self, key, build):
            return build()

    pipe = direct.DirectBackend.__new__(direct.DirectBackend)
    pipe.config = {"models": {"3d": {"mini": {"path": str(model), "loader": "hy3dgen.fake_preimported.Model"}}}}
    pipe._resolve = lambda stage, params: ("mini", {"subfolder": "mini"}, None)
    pipe._keeper = Keeper()
    pipe._log = lambda message: None
    pipe.out_root = tmp_path
    (tmp_path / "3d").mkdir()

    monkeypatch.setattr(direct, "use_low_memory", lambda config: True)
    pipe._run_3d({"image_path": str(image)})
    assert torch.get_default_dtype() == original_dtype
    monkeypatch.setattr(direct, "use_low_memory", lambda config: False)
    pipe._run_3d({"image_path": str(image)})
    assert seen == [(True, "cpu", torch.float32, torch.float16),
                    (True, "cpu", torch.float32, original_dtype)]
    assert devices == ["cuda", "cpu"]
    assert st.load_file is original_loader

    class FailingModel:
        @classmethod
        def from_pretrained(cls, ref, **kw):
            raise RuntimeError("loader failed")
    fake_module.Model = FailingModel
    monkeypatch.setattr(direct, "use_low_memory", lambda config: True)
    with pytest.raises(RuntimeError, match="loader failed"):
        pipe._run_3d({"image_path": str(image)})
    assert torch.get_default_dtype() == original_dtype
    assert devices[-2:] == ["cuda", "cpu"]

import subprocess
import sys
from types import SimpleNamespace


def test_vram_fallback_uses_total_not_free(monkeypatch):
    from backend import pipeline
    monkeypatch.setitem(pipeline._VRAM_GB_CACHE, 'v', None)
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(OSError('no nvidia-smi')))
    fake_cuda = SimpleNamespace(is_available=lambda: True,
                                mem_get_info=lambda: (2 * 1024**3, 8 * 1024**3))
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=fake_cuda))
    assert pipeline._vram_gb() == 8.0


def test_only_owned_image_models_released_and_busy_jobs_are_preserved(monkeypatch):
    from backend.backends import direct
    class Keeper:
        keys = ['image:sd', '3d:mini']
        def __init__(self): self.kept = None
        def unload(self, keep): self.kept = keep
    keeper = Keeper()
    backend = direct.DirectBackend.__new__(direct.DirectBackend)
    backend._keeper = keeper
    monkeypatch.setattr(direct, 'purge', lambda *a: None)
    with direct._INFERENCE_LOCK:
        assert not backend.release_image_models()
        assert keeper.kept is None
    assert backend.release_image_models()
    assert keeper.kept == ['3d:mini']

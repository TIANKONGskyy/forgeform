import pytest
from backend import capability_ui


@pytest.mark.parametrize("fn,args", [
    (capability_ui.do_paint, (None, None, "快速")),
    (capability_ui.do_refine, (None, None, 4)),
    (capability_ui.do_multiview, (None, None, None, None, "标准")),
])
def test_missing_inputs_do_not_release_shared_model(monkeypatch, fn, args):
    def unexpected():
        raise AssertionError("invalid input must not release a model")
    monkeypatch.setattr(capability_ui, "_free_gpu", unexpected)
    path, message = fn(*args)
    assert path is None and message

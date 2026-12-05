import json
from backend import timings
from backend import model_info


def test_timing_is_per_device_and_model(tmp_path, monkeypatch):
    monkeypatch.setattr(timings, '_LOCAL_FILE', tmp_path / 'times.jsonl')
    monkeypatch.setattr(timings, 'device_id', lambda: 'machine-a')
    assert timings.estimate('3d_fast', 'mini') == (0, 0)
    timings.record('3d_fast', 35, note='mini')
    timings.record('3d_fast', 80, note='other')
    assert timings.estimate('3d_fast', 'mini')[0] == 35
    monkeypatch.setattr(timings, 'device_id', lambda: 'machine-b')
    assert timings.estimate('3d_fast', 'mini') == (0, 0)


def test_llm_speed_is_not_mixed_between_models_or_devices(tmp_path, monkeypatch):
    monkeypatch.setattr(model_info, '_BENCH_JSONL', tmp_path / 'bench.jsonl')
    monkeypatch.setattr(timings, 'device_id', lambda: 'machine-a')
    model_info.append_sample({'model': 'a', 'predicted_tok_s': 10})
    model_info.append_sample({'model': 'b', 'predicted_tok_s': 50})
    assert model_info.llm_bench('a')['predicted_tok_s'] == 10
    monkeypatch.setattr(timings, 'device_id', lambda: 'machine-b')
    assert model_info.llm_bench('a') == {}

# -*- coding: utf-8 -*-
"""模型驻留管理（2026-12-04，宇凯："模型的加载卸载驻留，优化好了"）。

背景：原来后端只有一个模型槽位，切换模型/阶段就整体卸载再重载，
6 GB 笔记本上每次多等 12–15 秒（笔记本 #54 实测）。
"""
from __future__ import annotations

import pytest

from backend.backends import direct


def test_chat_model_is_released_again_after_it_can_reload(monkeypatch):
    from backend import describer, gpu_state, pipeline
    calls = []
    monkeypatch.setattr(pipeline, '_shared_release_allowed', lambda: True)
    monkeypatch.setattr(describer, '_agent_cfg_light', lambda: {'provider': 'ollama'})
    monkeypatch.setattr(gpu_state, 'is_chatting', lambda: False)
    monkeypatch.setattr(describer, 'ollama_stop', lambda: calls.append('release') or True)
    pipeline._release_chat_gpu()  # image generation
    pipeline._release_chat_gpu()  # another chat could have loaded the model before 3D
    assert calls == ['release', 'release']


def test_failed_model_release_is_not_reported_as_success(monkeypatch, capsys):
    from backend import describer, gpu_state, pipeline
    monkeypatch.setattr(pipeline, '_shared_release_allowed', lambda: True)
    monkeypatch.setattr(describer, '_agent_cfg_light', lambda: {'provider': 'ollama'})
    monkeypatch.setattr(gpu_state, 'is_chatting', lambda: False)
    monkeypatch.setattr(describer, 'ollama_stop', lambda: False)
    pipeline._release_chat_gpu()
    output = capsys.readouterr().out
    assert '未能确认' in output and '已卸载 Ollama' not in output


def test_cloud_generation_and_missing_3d_input_do_not_unload_chat(tmp_path, monkeypatch):
    from PIL import Image
    from types import SimpleNamespace
    from backend import pipeline, preprocess
    pipe = object.__new__(pipeline.Pipeline)
    pipe.config = {'models': {'image': {'cloud': {'cloud': True}},
                              '3d': {'cloud': {'cloud': True}}}}
    pipe.state = SimpleNamespace(selected_image_path='')
    releases = []
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: releases.append(True))
    monkeypatch.setattr(pipe, '_generate_images_cloud', lambda *args: [])
    assert pipe.generate_images('a cup', model_key='cloud') == []
    assert not pipe.generate_3d(model_key='cloud', image_path=str(tmp_path / 'missing.png')).success
    source = tmp_path / 'source.png'
    Image.new('RGB', (16, 16), 'white').save(source)
    monkeypatch.setattr(preprocess, 'prepare', lambda *args, **kwargs:
                        {'ok': True, 'path': str(source), 'steps': []})
    monkeypatch.setattr(pipe, '_generate_3d_cloud', lambda *args: 'cloud-result')
    assert pipe.generate_3d(model_key='cloud', image_path=str(source)) == 'cloud-result'
    assert releases == []


def _keeper(monkeypatch, free=20.0, policy="auto", reserve=0.6):
    monkeypatch.setattr(direct, "free_vram_gb", lambda: free)
    return direct._ModelKeeper(log=lambda *a: None, policy=policy, reserve_gb=reserve)


def test_keeps_both_models_when_vram_allows(monkeypatch):
    k = _keeper(monkeypatch, free=20.0)
    built = []

    def build(name):
        return lambda: built.append(name) or {"name": name}

    k.get("a", build("a"), need_gb=5)
    k.get("b", build("b"), need_gb=5)
    assert built == ["a", "b"]
    assert len(k) == 2
    assert k.loads == 2


def test_reuses_same_key_without_reload(monkeypatch):
    k = _keeper(monkeypatch)
    calls = []
    obj = object()
    assert k.get("a", lambda: calls.append(1) or obj, need_gb=5) is obj
    assert k.get("a", lambda: calls.append(1) or obj, need_gb=5) is obj
    assert len(calls) == 1 and k.loads == 1


def test_evicts_least_recent_when_vram_tight(monkeypatch):
    free = {"gb": 12.0}
    monkeypatch.setattr(direct, "free_vram_gb", lambda: free["gb"])
    k = direct._ModelKeeper(log=lambda *a: None, policy="auto", reserve_gb=0.6)
    k.get("a", lambda: "A", need_gb=4)
    k.get("b", lambda: "B", need_gb=4)
    assert len(k) == 2                     # 12 GB 够放两个 4 GB
    free["gb"] = 3.0                       # 显存被别的进程吃掉
    k.get("c", lambda: "C", need_gb=5)
    assert "a" not in k.keys               # 最久没用的先走
    assert k.keys[-1] == "c"


def test_single_policy_never_keeps_more_than_one(monkeypatch):
    k = _keeper(monkeypatch, free=40.0, policy="single")
    k.get("a", lambda: "A", need_gb=4)
    k.get("b", lambda: "B", need_gb=4)
    assert k.keys == ["b"]


def test_keep_policy_keeps_everything(monkeypatch):
    free = {"gb": 2.0}
    monkeypatch.setattr(direct, "free_vram_gb", lambda: free["gb"])
    k = direct._ModelKeeper(log=lambda *a: None, policy="keep", reserve_gb=0.0)
    k.get("a", lambda: "A", need_gb=4)
    k.get("b", lambda: "B", need_gb=4)
    assert len(k) == 2                     # keep 策略下不主动卸


def test_trim_keeps_only_recent(monkeypatch):
    k = _keeper(monkeypatch, free=40.0)
    for name in ("a", "b", "c"):
        k.get(name, lambda n=name: n, need_gb=2)
    k.trim(1)
    assert k.keys == ["c"]
    assert k.stats()["resident"] == ["c"]


def test_stats_reports_policy_and_loads(monkeypatch):
    k = _keeper(monkeypatch, free=40.0)
    k.get("a", lambda: "A", need_gb=2)
    stats = k.stats()
    assert stats["policy"] == "auto" and stats["loads"] == 1
    assert stats["resident"] == ["a"]


def test_unknown_free_vram_unloads_before_load(monkeypatch):
    """探测不到显存时保守处理：先卸干净再加载，宁慢不 OOM。"""
    monkeypatch.setattr(direct, "free_vram_gb", lambda: 0.0)
    k = direct._ModelKeeper(log=lambda *a: None, policy="auto", reserve_gb=0.6)
    k.get("a", lambda: "A", need_gb=4)
    k.get("b", lambda: "B", need_gb=4)
    assert k.keys == ["b"]


def test_waiting_job_does_not_replace_running_job(monkeypatch):
    import threading
    from types import SimpleNamespace

    backend = direct.DirectBackend.__new__(direct.DirectBackend)
    backend._lock = threading.Lock()
    backend._jobs, backend._job_metadata = {}, {}
    backend._keeper = SimpleNamespace(unload=lambda: None)
    backend._current = None
    backend._interrupted = False
    entered, release = threading.Event(), threading.Event()
    seen = []
    monkeypatch.setattr(direct, 'purge', lambda *_: None)
    def run(params):
        seen.append(backend._current['params']['name'])
        if params['name'] == 'first':
            entered.set()
            assert release.wait(5)
        return []
    backend._run_image = run
    first = threading.Thread(target=backend.submit_workflow, args=({'stage': 'image', 'params': {'name': 'first'}},))
    second = threading.Thread(target=backend.submit_workflow, args=({'stage': 'image', 'params': {'name': 'second'}},))
    first.start()
    assert entered.wait(5)
    second.start()
    try:
        assert backend._current['params']['name'] == 'first'
    finally:
        release.set()
        first.join(5)
        second.join(5)
    assert seen == ['first', 'second']

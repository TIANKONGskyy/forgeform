from types import SimpleNamespace

from ui import handlers_capability as cap


def test_capability_missing_reference_reports_in_chat(monkeypatch):
    messages = []
    conv = SimpleNamespace(_append_conversation=lambda state, role, content, ai_reply: messages.append(ai_reply))
    deps = SimpleNamespace(conv=conv, _update_ui=lambda state, ring=None: ("ui",))
    monkeypatch.setattr(cap.pm, "save_project", lambda state: None)
    monkeypatch.setattr(cap, "ring_html", lambda *args, **kwargs: "progress")
    results = list(cap.run({"action": "paint", "params": {}}, {}, deps))
    assert len(results) == 2
    assert all(len(result) == 3 for result in results)
    assert "需要一张参考图" in messages[-1]


def test_capability_success_updates_current_model(monkeypatch, tmp_path):
    from backend import capability_ui
    path = tmp_path / "rigged.glb"
    path.write_bytes(b"model")
    messages = []
    conv = SimpleNamespace(_append_conversation=lambda state, role, content, ai_reply: messages.append(ai_reply))
    deps = SimpleNamespace(conv=conv, _update_ui=lambda state, ring=None: ("ui",))
    monkeypatch.setattr(cap.pm, "save_project", lambda state: None)
    monkeypatch.setattr(cap, "ring_html", lambda *args, **kwargs: "progress")
    monkeypatch.setattr(cap, "_mesh_metrics", lambda path: {})
    monkeypatch.setattr(cap.asset_store, "register", lambda *args, **kwargs: {"id": "asset1"})
    monkeypatch.setattr(capability_ui, "do_rig", lambda *args: (str(path), "完成"))
    state = {}
    results = list(cap.run({"action": "rig", "input": "original.glb"}, state, deps))
    assert len(results) == 2
    assert state["glb_path"] == state["rigged_path"] == str(path)
    assert "骨骼绑定完成" in messages[-1]


def test_motion_does_not_claim_standalone_animation_is_user_model(monkeypatch):
    from backend import capability_ui
    messages = []
    conv = SimpleNamespace(_append_conversation=lambda state, role, content, ai_reply: messages.append(ai_reply))
    deps = SimpleNamespace(conv=conv, _update_ui=lambda state, ring=None: ("ui",))
    monkeypatch.setattr(cap.pm, "save_project", lambda state: None)
    monkeypatch.setattr(cap, "ring_html", lambda *args, **kwargs: "progress")
    monkeypatch.setattr(capability_ui, "do_motion", lambda *args: (_ for _ in ()).throw(AssertionError("must not execute")))
    state = {"glb_path": "user.glb"}
    list(cap.run({"action": "motion", "input": "user.glb", "params": {"bvh": "walk.bvh"}}, state, deps))
    assert "请" in messages[-1] and "GLB" in messages[-1]
    assert "motion_path" not in state

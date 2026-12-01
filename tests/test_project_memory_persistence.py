import json


def test_cleared_memory_stays_cleared_after_reload(tmp_path, monkeypatch):
    from backend import project_manager as pm

    monkeypatch.setattr(pm, "PROJECTS_DIR", tmp_path)
    state = pm.create_project()
    state.update(user_prompt="初始需求", base_prompt="旧需求", req_notes=["旧修改"],
                 refinements=["旧细化"], auto_params={"color": "red"})
    pm.save_project(state)
    state.update(base_prompt="", req_notes=[], refinements=[], auto_params={})
    pm.save_project(state)
    restored = pm.load_project(state["folder"])
    assert restored["base_prompt"] == ""
    assert restored["req_notes"] == []
    assert restored["refinements"] == []
    assert restored["auto_params"] == {}


def test_failed_json_serialization_preserves_previous_history(tmp_path):
    import pytest
    from backend import project_manager as pm

    path = tmp_path / "conversation.json"
    path.write_text('[{"role":"user","content":"保留"}]', encoding="utf-8")
    with pytest.raises(TypeError):
        pm._atomic_json(path, [object()])
    assert json.loads(path.read_text(encoding="utf-8"))[0]["content"] == "保留"


def test_switching_to_older_same_size_model_updates_history(tmp_path, monkeypatch):
    import os
    from backend import project_manager as pm

    monkeypatch.setattr(pm, "PROJECTS_DIR", tmp_path / "projects")
    first, second = tmp_path / "first.glb", tmp_path / "second.glb"
    first.write_bytes(b"AAAA")
    second.write_bytes(b"BBBB")
    os.utime(second, (1, 1))
    state = pm.create_project()
    state.update(glb_path=str(first), selected_idx=2)
    pm.save_project(state)
    state["glb_path"] = str(second)
    pm.save_project(state)
    restored = pm.load_project(state["folder"])
    assert restored["selected_idx"] == -1
    assert __import__("pathlib").Path(restored["glb_path"]).read_bytes() == b"BBBB"


def test_cleared_model_stays_hidden_without_deleting_backup(tmp_path, monkeypatch):
    from pathlib import Path
    from backend import project_manager as pm

    monkeypatch.setattr(pm, "PROJECTS_DIR", tmp_path / "projects")
    source = tmp_path / "model.glb"
    source.write_bytes(b"model")
    state = pm.create_project()
    state["glb_path"] = str(source)
    pm.save_project(state)
    backup = Path(state["path"]) / "model.glb"
    state["glb_path"] = ""
    pm.save_project(state)
    assert pm.load_project(state["folder"])["glb_path"] == ""
    assert backup.read_bytes() == b"model"


def test_project_name_cannot_escape_project_directory(tmp_path, monkeypatch):
    import pytest
    from backend import project_manager as pm

    monkeypatch.setattr(pm, "PROJECTS_DIR", tmp_path / "projects")
    with pytest.raises(ValueError):
        pm.save_project({"folder": "../outside"})
    assert not (tmp_path / "outside").exists()


def test_corrupt_history_is_not_silently_replaced(tmp_path, monkeypatch):
    from pathlib import Path
    import pytest
    from backend import project_manager as pm

    monkeypatch.setattr(pm, "PROJECTS_DIR", tmp_path / "projects")
    state = pm.create_project()
    history = Path(state["path"]) / "conversation.json"
    history.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="对话历史无法读取"):
        pm.load_project(state["folder"])
    assert history.read_text(encoding="utf-8") == "{broken"


def test_candidate_order_and_selected_reference_survive_reload(tmp_path, monkeypatch):
    from pathlib import Path
    from backend import project_manager as pm

    monkeypatch.setattr(pm, "PROJECTS_DIR", tmp_path / "projects")
    state = pm.create_project()
    folder = Path(state["path"]) / "candidates"
    first, second, stale = folder / "ref_z.png", folder / "ref_a.png", folder / "stale.png"
    for f in (first, second, stale):
        f.write_bytes(f.name.encode())
    state.update(candidates=[str(first), str(second)], selected=str(second), selected_idx=1)
    pm.save_project(state)
    restored = pm.load_project(state["folder"])
    assert restored["candidates"] == [str(first), str(second)]
    assert restored["selected"] == str(second) and restored["selected_idx"] == 1

    state.update(candidates=[], selected="", selected_idx=-1)
    pm.save_project(state)
    restored = pm.load_project(state["folder"])
    assert restored["candidates"] == [] and restored["selected"] == ""
    assert stale.is_file()

from backend.model_command import resolve

ROWS = [
    {"kind": "image", "key": "flux", "name": "FLUX.2 Klein 4B · flux.safetensors", "installed": True},
    {"kind": "3d", "key": "hunyuan21", "name": "Hunyuan3D 2.1", "installed": False},
]


def test_switch_only_explicit_and_installed():
    assert resolve("切换到 FLUX.2 Klein 4B", ROWS)["key"] == "flux"
    assert resolve("介绍 FLUX.2 Klein 4B", ROWS) is None
    assert "尚未安装" in resolve("换成 Hunyuan3D 2.1", ROWS)["error"]
    assert resolve("使用 flux_extra", ROWS) is None


def test_switch_rejects_ambiguous_names():
    rows = [{"kind": k, "key": k, "name": "Shared", "installed": True} for k in ("image", "3d")]
    assert "歧义" in resolve("改用 Shared", rows)["error"]


def test_chat_switch_persists_and_does_not_call_agent(monkeypatch):
    from types import SimpleNamespace
    from backend import model_manager, project_manager
    from ui.handlers_chat import submit
    state = {"folder": "one", "conversation": []}
    class Conversation:
        current_project = state
        def _append_conversation(self, current, role, text, reply=""):
            current["conversation"].append({"role": role, "content": text, "ai_reply": reply})
    saved = []
    monkeypatch.setattr(model_manager, "list_models", lambda: ROWS)
    monkeypatch.setattr(project_manager, "save_project", lambda current: saved.append(dict(current)))
    dependencies = SimpleNamespace(conv=Conversation(), _update_ui=lambda current: ("updated",),
        _update_ui_with_note=lambda *args, **kwargs: ("pending",))
    result = list(submit("切换到 FLUX.2 Klein 4B", state, dependencies))
    assert result[-1][1]["image_model"] == "flux"
    assert saved[-1]["image_model"] == "flux"
    assert dependencies.conv.current_project is state
    assert "已切换" in state["conversation"][-1]["ai_reply"]

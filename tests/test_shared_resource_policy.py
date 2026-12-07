from unittest.mock import Mock


def test_default_paths_do_not_unload_shared_services(monkeypatch):
    import subprocess
    import urllib.request
    from backend import agent, capability_ui, conversation, describer, idle_watchdog, prompt_enhancer

    # 2026-12-06：本机 config.json 有 runtime.keep_models=false（低显存机器刻意让共享
    # 服务可释放），而这条测试断言的是"默认配置"。所以把配置读值隔离掉，
    # 否则同一份代码在这台机器上必挂、换台机器又通过。
    from backend import resource_policy
    monkeypatch.setattr(resource_policy, "_config_keep_models", lambda: None)
    monkeypatch.delenv("FORGEFORM_ALLOW_SHARED_RELEASE", raising=False)
    monkeypatch.delenv("FORGEFORM_ALLOW_SHARED_STOP", raising=False)
    post = Mock()
    urlopen = Mock()
    run = Mock()
    monkeypatch.setattr(prompt_enhancer.requests, "post", post)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(subprocess, "run", run)
    assert capability_ui._free_gpu() == "保留共享服务模型"
    conversation._free_tuned_for_gpu_work()
    agent._free_comfy_models()
    assert not agent.unload_tuned()
    assert not describer.ollama_stop()
    assert not describer.unload_ollama()
    assert not describer.strata_stop()
    assert not idle_watchdog._free(8188)
    assert idle_watchdog.start({}) is None
    prompt_enhancer._free_comfyui_vram()
    prompt_enhancer._release("shared")
    prompt_enhancer._unload_expert()
    prompt_enhancer._llamacpp_release()
    post.assert_not_called()
    urlopen.assert_not_called()
    run.assert_not_called()


def test_service_stop_requires_separate_explicit_opt_in(monkeypatch):
    from backend.resource_policy import allow_shared_release, allow_shared_stop
    monkeypatch.setenv("FORGEFORM_ALLOW_SHARED_RELEASE", "1")
    monkeypatch.delenv("FORGEFORM_ALLOW_SHARED_STOP", raising=False)
    assert allow_shared_release() and not allow_shared_stop()
    monkeypatch.setenv("FORGEFORM_ALLOW_SHARED_STOP", "1")
    assert allow_shared_stop()


def test_opt_in_does_not_unload_busy_comfy(monkeypatch):
    from backend import agent, prompt_enhancer, resource_policy

    monkeypatch.setenv("FORGEFORM_ALLOW_SHARED_RELEASE", "1")
    monkeypatch.setattr(resource_policy, "comfy_queue_idle", lambda port: False)
    post_agent = Mock()
    post_prompt = Mock()
    monkeypatch.setattr(agent, "_post", post_agent)
    monkeypatch.setattr(prompt_enhancer.requests, "post", post_prompt)
    monkeypatch.setattr(prompt_enhancer.time, "sleep", lambda _: None)
    agent._free_comfy_models()
    prompt_enhancer._free_comfyui_vram()
    post_agent.assert_not_called()
    post_prompt.assert_not_called()

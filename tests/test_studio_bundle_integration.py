import json
from types import SimpleNamespace

import pytest
from backend.backends.recommend import Download, Profile
from backend.studio import CommandFailed, Studio


def _studio(tmp_path):
    (tmp_path / '.venv').mkdir()
    (tmp_path / '.venv' / '.deps-ok').touch()
    (tmp_path / 'config.json').write_text('{"before":true}', encoding='utf-8')
    app = Studio(tmp_path)
    app.plans['laptop'] = Profile('laptop', 'laptop', '', 'direct', downloads=[
        Download('framework', 'pydeps', 'deps'),
        Download('image', 'sd15', 'org/image', str(tmp_path / 'models' / 'image'), ['model_index.json'], []),
        Download('mesh', 'other', 'org/mesh', str(tmp_path / 'models' / 'mesh'), ['*.yaml'], []),
    ], config_patch={'backend': {'mode': 'direct'}})
    return app


def test_studio_downloads_models_during_dependency_install_and_commits_on_success(tmp_path, monkeypatch):
    import threading
    app = _studio(tmp_path)
    commands = []; manifests = []
    dependency_started = threading.Event(); bundle_started = threading.Event()
    def command(argv, **kwargs):
        commands.append(argv)
        if any(str(x).endswith('fetch_bundle.py') for x in argv):
            path = argv[argv.index('--manifest') + 1]
            manifests.append(json.loads(open(path, encoding='utf-8').read()))
            bundle_started.set()
            assert dependency_started.wait(5)
        elif any('torch' in str(x) for x in argv):
            dependency_started.set()
            assert bundle_started.wait(5)
    app.command = command
    monkeypatch.setattr('backend.studio.subprocess.run', lambda *a, **k: SimpleNamespace(stdout=''))
    app.install('laptop')
    assert len(manifests) == 1 and [x['repo'] for x in manifests[0]] == ['org/image', 'org/mesh']
    assert all(x['mirror'] == 'auto' for x in manifests[0])  # #167: 不再把 SD1.5 等钉死 hf 直连
    bundle = next(i for i, cmd in enumerate(commands) if any(str(x).endswith('fetch_bundle.py') for x in cmd))
    assert any('transformers==5.14.1' in cmd for cmd in commands)
    assert commands[bundle][commands[bundle].index('--threads') + 1] == '8'
    assert commands[bundle][commands[bundle].index('--file-workers') + 1] == '2'
    assert json.loads((tmp_path / 'config.json').read_text(encoding='utf-8'))['backend']['mode'] == 'direct'
    assert not list((tmp_path / 'temp').glob('ff-download-*.json'))


def test_failed_bundle_does_not_commit_config(tmp_path):
    app = _studio(tmp_path)
    def command(argv):
        if any(str(x).endswith('fetch_bundle.py') for x in argv):
            raise RuntimeError('one repository failed')
    app.command = command
    with pytest.raises(RuntimeError, match='repository failed'):
        app.install('laptop')
    assert json.loads((tmp_path / 'config.json').read_text(encoding='utf-8')) == {'before': True}
    assert not list((tmp_path / 'temp').glob('ff-download-*.json'))


def test_download_failure_reports_last_mirror_error(tmp_path):
    app = _studio(tmp_path)
    app.job['install_tasks'] = [{'key': 'models', 'label': '图片与建模模型', 'state': 'waiting'}]
    item = Download('image', 'sd15', 'stable-diffusion-v1-5/stable-diffusion-v1-5',
                    str(tmp_path / 'models' / 'image'), ['model_index.json'], [])

    def command(argv):
        raise CommandFailed(1, '[stable-diffusion-v1-5/stable-diffusion-v1-5] 列文件失败（https://huggingface.co）\n'
                               '[stable-diffusion-v1-5/stable-diffusion-v1-5] 所有候选源均无法列出文件\n')

    app.command = command
    with pytest.raises(RuntimeError, match='模型下载失败.*所有候选源均无法列出文件'):
        app._download_models([item])
    task = next(t for t in app.job['install_tasks'] if t['key'] == 'models')
    assert '模型下载失败' in task['detail']


def test_environment_chat_and_models_run_concurrently(tmp_path, monkeypatch):
    import threading
    app = _studio(tmp_path)
    app.plans['laptop'].downloads[0:0] = [Download('framework', 'ollama', 'installer'),
                                          Download('llm', 'chat', 'test-model')]
    barrier = threading.Barrier(3, timeout=5)
    seen = []
    def prerequisites(items):
        if not items:
            return
        lane = 'chat' if items[0].plugin_id == 'ollama' else 'environment'
        seen.append(lane)
        barrier.wait()
    def models(items):
        seen.append('models')
        barrier.wait()
    app._install_prerequisites = prerequisites
    app._install_chat = prerequisites
    app._download_models = models
    monkeypatch.setattr('backend.studio.subprocess.run', lambda *a, **k: SimpleNamespace(stdout=''))
    app.install('laptop')
    assert set(seen) == {'environment', 'chat', 'models'}
    assert all(task['state'] == 'done' for task in app.job['install_tasks'])


def test_background_failure_stops_other_work_and_keeps_config(tmp_path, monkeypatch):
    import threading
    app = _studio(tmp_path)
    env_started = threading.Event()
    stopped = threading.Event()
    def env(items):
        env_started.set()
        assert stopped.wait(5)
    def models(items):
        assert env_started.wait(5)
        raise RuntimeError('model source failed')
    app._install_prerequisites = env
    app._download_models = models
    monkeypatch.setattr(app, '_stop_children', lambda *a: stopped.set())
    with pytest.raises(RuntimeError, match='model source failed'):
        app.install('laptop')
    assert json.loads((tmp_path / 'config.json').read_text(encoding='utf-8')) == {'before': True}


def test_multiple_ollama_models_are_pulled_concurrently(tmp_path, monkeypatch):
    import threading
    app = Studio(tmp_path)
    barrier = threading.Barrier(2, timeout=5)
    seen = []
    monkeypatch.setattr(app, '_ensure_ollama', lambda: 'ollama')
    monkeypatch.setattr(app, '_verify_ollama_models', lambda models: None)
    def command(argv):
        seen.append(argv[2])
        barrier.wait()
    app.command = command
    app._install_chat([Download('llm', 'chat', 'model-one'), Download('llm', 'chat', 'model-two')])
    assert set(seen) == {'model-one', 'model-two'}


def test_four_repositories_use_four_model_workers(tmp_path):
    app = Studio(tmp_path)
    calls = []
    app.command = calls.append
    items = [Download('image', str(i), 'org/model' + str(i), str(tmp_path / str(i))) for i in range(4)]
    app._download_models(items)
    assert calls[0][calls[0].index('--workers') + 1] == '4'
    assert calls[0][calls[0].index('--file-workers') + 1] == '2'


def test_cancel_cannot_miss_child_between_launch_and_registration(tmp_path, monkeypatch):
    import threading
    app = Studio(tmp_path)
    entered = threading.Event(); allow_launch = threading.Event(); stopped = threading.Event()
    class Child:
        pid = 12345
        stdout = []
        def poll(self): return None if not stopped.is_set() else 0
        def terminate(self): stopped.set()
        def wait(self):
            assert stopped.wait(5)
            return 1
    child = Child()
    def launch(*args, **kwargs):
        entered.set()
        assert allow_launch.wait(5)
        return child
    monkeypatch.setattr('backend.studio.subprocess.Popen', launch)
    monkeypatch.setattr('backend.studio.subprocess.run', lambda *args, **kwargs: stopped.set())
    errors = []
    def run_command():
        try: app.command(['fake'])
        except RuntimeError as exc: errors.append(str(exc))
    worker = threading.Thread(target=run_command); worker.start()
    assert entered.wait(5)
    cancel = threading.Thread(target=app.cancel); cancel.start()
    assert not app.cancelled.wait(.1)
    allow_launch.set()
    cancel.join(5); worker.join(5)
    assert not cancel.is_alive() and not worker.is_alive() and stopped.is_set()
    assert errors and '取消' in errors[0]

import json
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from tools import diagnostic_receiver
from tools.diagnostic_receiver import make_server


def test_write_only_receiver_requires_token_and_strict_schema(tmp_path):
    token = 'a' * 40
    server = make_server('127.0.0.1', 0, tmp_path, token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}/v1/diagnostics'
    report = {'format': 1, 'version': '3.43.1', 'files_checked': ['studio-app.log'],
              'conditions': {'pip_no_output': 1}}
    def post(data, key):
        request = urllib.request.Request(url, data=json.dumps(data).encode(), method='POST',
                                         headers={'Authorization': 'Bearer ' + key})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    try:
        assert post(report, 'bad')[0] == 401
        assert post(dict(report, prompt='private'), token)[0] == 400
        assert post(dict(report, conditions={'anything': 1}), token)[0] == 400
        status, result = post(report, token)
        assert status == 201 and len(result['id']) == 32
        saved = json.loads((tmp_path / (result['id'] + '.json')).read_text())
        assert saved['report'] == report
        assert len(list(tmp_path.glob('*.json'))) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_studio_to_receiver_and_concurrent_limit(tmp_path, monkeypatch):
    from backend.studio import Studio
    token = 'b' * 40
    monkeypatch.setattr(diagnostic_receiver, 'MAX_REPORTS', 2)
    server = make_server('127.0.0.1', 0, tmp_path / 'received', token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    app = Studio(tmp_path / 'install')
    app.job['logs'] = ['依赖安装仍在处理（已 30 秒无新输出）。 secret prompt']
    try:
        app.diagnostic_enable({'enabled': True, 'endpoint': f'http://127.0.0.1:{server.server_port}', 'token': token})
        result = app.diagnostic_upload()
        saved = json.loads((tmp_path / 'received' / (result['id'] + '.json')).read_text())
        assert saved['report']['conditions']['pip_no_output'] == 1
        assert 'secret prompt' not in json.dumps(saved)
        def send():
            try:
                return app.diagnostic_upload()['ok']
            except urllib.error.HTTPError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=5) as pool:
            outcomes = list(pool.map(lambda _: send(), range(5)))
        assert outcomes.count(True) == 1
        assert outcomes.count(507) == 4
        assert len(list((tmp_path / 'received').glob('*.json'))) == 2
    finally:
        server.shutdown(); server.server_close(); thread.join()

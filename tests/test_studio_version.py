import json
import threading
from urllib.request import Request, urlopen

import pytest

from backend.studio import Studio, make_server


def test_version_check_endpoint_reports_update(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    monkeypatch.setattr(app, 'version_check', lambda: {'ok': True, 'current': '1.0', 'latest': '2.0', 'newer': True})
    server = make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f'http://127.0.0.1:{server.server_port}/api/version') as response:
            data = json.load(response)
        assert data['newer'] and data['latest'] == '2.0'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_version_update_blocks_running_creative_process(tmp_path):
    app = Studio(tmp_path)
    app.app = type('Running', (), {'poll': lambda self: None})()
    with pytest.raises(RuntimeError, match='关闭铸想'):
        app.version_update()


def test_version_update_is_tracked_as_cancellable_command(tmp_path):
    app = Studio(tmp_path)
    commands = []
    app.command = commands.append
    app.version_update()
    assert len(commands) == 1 and 'auto_update' in commands[0][-1]

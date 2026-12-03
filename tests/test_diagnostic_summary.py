import json

from backend.diagnostic_summary import collect


def test_summary_contains_only_known_signals_not_log_content(tmp_path):
    (tmp_path / 'VERSION').write_text('3.43.1')
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / 'studio-app.log').write_text(
        'secret=abc123 prompt=my-secret-image C:\\Users\\private\\x\n'
        'ComfyUI: WinError 267 目录名称无效 secret=abc123\n'
        'HTTP Error 404: secret=abc123\n', encoding='utf-8')
    (logs / 'private.txt').write_text('secret', encoding='utf-8')
    result = collect(tmp_path)
    assert result['version'] == '3.43.1'
    assert result['conditions'] == {'comfy_invalid_directory': 1, 'model_request_404': 1}
    assert result['files_checked'] == ['studio-app.log']
    encoded = json.dumps(result)
    assert all(secret not in encoded for secret in ('abc123', 'my-secret-image', 'private'))


def test_log_symlink_not_followed(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir()
    outside = tmp_path / 'outside'
    outside.write_text('HTTP Error 404')
    path = logs / 'studio-app.log'
    try:
        path.symlink_to(outside)
    except OSError:
        return
    assert not collect(tmp_path)['files_checked']

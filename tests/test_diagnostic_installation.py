from backend.diagnostic_summary import installation_snapshot
from tools.diagnostic_receiver import validate_report


def test_snapshot_maps_install_activity_without_disclosing_raw_data():
    job = {'install_tasks': [{'key': 'environment', 'state': 'running',
                              'detail': '正在安装 PyTorch 与 NVIDIA 推理组件 · private'}],
           'logs': ['Collecting torch>=2.0', 'Downloading https://secret.example/token',
                    'ERROR: ReadTimeout private-user-secret']}
    assert installation_snapshot(job) == {'stage': 'pytorch', 'state': 'running',
                                          'package': 'torch', 'last_error': 'network_timeout', 'source': 'unknown'}


def test_torch_source_and_new_idle_timeout_are_safe_codes():
    from backend.diagnostic_summary import summarize_lines
    line = '依赖安装连续 180 秒无输出且无可观察读写，已停止'
    job = {'install_tasks': [{'key': 'environment', 'state': 'failed',
                              'detail': '正在安装 PyTorch 与 NVIDIA 推理组件 · 阿里云镜像'}],
           'logs': [line]}
    result = installation_snapshot(job)
    assert result['source'] == 'aliyun'
    assert result['last_error'] == 'pip_idle_timeout'
    assert summarize_lines([line])['pip_no_output'] == 1


def test_receiver_accepts_both_versions_and_rejects_arbitrary_strings():
    base = {'format': 1, 'version': '3.44.0', 'files_checked': [], 'conditions': {}}
    assert validate_report(base) == base
    report = {**base, 'format': 2, 'installation': {'stage': 'pytorch', 'state': 'running',
                                                    'package': 'torch', 'last_error': 'network_timeout'}}
    assert validate_report(report) == report
    report['installation']['package'] = 'secret-user-data'
    import pytest
    with pytest.raises(ValueError):
        validate_report(report)


def test_version_two_upload_over_http(tmp_path):
    import threading
    from backend.diagnostic_client import upload
    from tools.diagnostic_receiver import make_server
    token = 't' * 40
    server = make_server('127.0.0.1', 0, tmp_path, token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        report = {'format': 2, 'version': '3.44.0', 'files_checked': [], 'conditions': {},
                  'installation': {'stage': 'pytorch', 'state': 'running',
                                   'package': 'torch', 'last_error': 'network_timeout'}}
        result = upload(f'http://127.0.0.1:{server.server_port}', token, report)
        assert (tmp_path / (result['id'] + '.json')).is_file()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

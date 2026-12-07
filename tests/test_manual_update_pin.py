from backend.studio import Studio
from tools import bootstrap


def test_pin_only_skips_automatic_updates(tmp_path, monkeypatch):
    pin = tmp_path / 'runtime' / 'pin-version'
    pin.parent.mkdir()
    pin.write_text('4.6.1', encoding='utf-8')
    monkeypatch.setattr(bootstrap, 'ROOT', tmp_path)
    calls = []
    monkeypatch.setattr(bootstrap, 'check_update', lambda: calls.append(True) or {'ok': False})
    assert bootstrap.auto_update()['skipped'] == 'pinned'
    assert calls == []
    assert bootstrap.auto_update(ignore_pin=True)['skipped'] == 'no-network'
    assert calls == [True]


def test_manual_update_ignores_pin_and_uses_cancellable_command(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    monkeypatch.setattr(app, 'launch', lambda: None)
    monkeypatch.setattr(app, 'command', lambda argv: calls.append(argv))
    app.version_update()
    assert len(calls) == 1 and 'auto_update(quiet=True,ignore_pin=True)' in calls[0][-1]

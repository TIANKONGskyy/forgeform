from pathlib import Path
import pytest
from backend import asset_clipboard, assets


def test_copy_registered_file_uses_resolved_asset_inside_library(tmp_path, monkeypatch):
    library = tmp_path / 'assets'
    library.mkdir()
    path = library / 'cup.stl'
    path.write_bytes(b'asset')
    monkeypatch.setattr(assets, 'ASSETS', library)
    monkeypatch.setattr(assets, 'list_assets', lambda **kw: [{'id': 'abc', 'file': str(path)}])
    copied = []
    monkeypatch.setattr(asset_clipboard, '_put_file_on_windows_clipboard', copied.append)
    assert '已复制文件' in asset_clipboard.copy_registered_file('abc')
    assert copied == [path.resolve()]
    with pytest.raises(ValueError, match='未登记'):
        asset_clipboard.copy_registered_file('unknown')


def test_copy_rejects_registered_path_outside_library(tmp_path, monkeypatch):
    library = tmp_path / 'assets'
    library.mkdir()
    path = tmp_path / 'outside.stl'
    path.write_bytes(b'asset')
    monkeypatch.setattr(assets, 'ASSETS', library)
    monkeypatch.setattr(assets, 'list_assets', lambda **kw: [{'id': 'abc', 'file': str(path)}])
    monkeypatch.setattr(asset_clipboard, '_put_file_on_windows_clipboard', lambda p: pytest.fail('should not copy'))
    with pytest.raises(ValueError, match='不在铸想产物库'):
        asset_clipboard.copy_registered_file('abc')

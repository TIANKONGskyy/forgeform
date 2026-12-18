import zipfile
import pytest
from tools import fetch_torch_wheels as fetcher

NAME = 'torch-2.14.1+cu126-cp311-cp311-win_amd64.whl'


def test_wheel_download_is_validated_and_cached(monkeypatch, tmp_path):
    def download(url, dest, size, **kwargs):
        assert '%2Bcu126' in url
        assert kwargs['threads'] == 4
        with zipfile.ZipFile(dest, 'w') as archive:
            archive.writestr('torch/__init__.py', '')
        return True
    monkeypatch.setattr(fetcher, 'download_file', download)
    assert fetcher.fetch_one('https://mirrors.aliyun.com/pytorch-wheels/cu126/', tmp_path, NAME).is_file()


def test_corrupt_cache_is_not_installed(monkeypatch, tmp_path):
    def download(url, dest, size, **kwargs):
        dest.write_bytes(b'not a wheel')
        return True
    monkeypatch.setattr(fetcher, 'download_file', download)
    with pytest.raises(RuntimeError, match='校验失败'):
        fetcher.fetch_one('https://mirrors.aliyun.com/pytorch-wheels/cu126/', tmp_path, NAME)
    assert not (tmp_path / NAME).exists()


def test_accepts_official_and_sjtu_mirrors(monkeypatch, tmp_path):
    """#167 后续：官方 56MB/s、SJTU 35MB/s 是实测最快源，不能再被白名单拒绝。"""
    calls = []

    def download(url, dest, size, **kwargs):
        calls.append(url)
        with zipfile.ZipFile(dest, 'w') as archive:
            archive.writestr('torch/__init__.py', '')
        return True

    monkeypatch.setattr(fetcher, 'download_file', download)
    for mirror in ('https://download.pytorch.org/whl/cu126/',
                   'https://mirror.sjtu.edu.cn/pytorch-wheels/cu126/'):
        assert fetcher.fetch_one(mirror, tmp_path, NAME).is_file()
    assert any(u.startswith('https://download.pytorch.org/whl/cu126/torch-') for u in calls)
    assert any(u.startswith('https://mirror.sjtu.edu.cn/pytorch-wheels/cu126/torch-') for u in calls)


def test_rejects_unknown_mirror(tmp_path):
    with pytest.raises(ValueError, match='不支持'):
        fetcher.fetch_one('https://example.com/pytorch-wheels/cu126/', tmp_path, NAME)

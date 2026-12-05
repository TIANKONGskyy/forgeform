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

import json

import pytest

from boot import ff_boot


def test_release_lookup_tries_mirrors_then_direct(monkeypatch):
    calls = []

    def request(url, **kwargs):
        calls.append(url)
        if len(calls) < 3:
            raise OSError('unavailable')
        return ff_boot._Resp(200, {}, json.dumps([{'tag_name': 'v1'}]).encode())

    monkeypatch.setattr(ff_boot, '_req', request)
    assert ff_boot.resolve_tag() == 'v1'
    assert len(calls) == 3
    # 站点清单是发布事实来源；Gitee/GitHub 只做兜底。
    assert calls[0].startswith('https://zykt.space/')
    assert calls[1].startswith('https://gitee.com/')
    assert any(c.startswith('https://api.github.com/') for c in calls)


def test_asset_download_tries_next_mirror_on_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(ff_boot, 'mirror_urls', lambda path: ['https://one/a', 'https://two/a'])
    monkeypatch.setattr(ff_boot, '_head', lambda url: (4, False))
    calls = []

    def download(url, dest, size, ranges, conns):
        calls.append(url)
        if len(calls) == 1:
            raise RuntimeError('broken connection')
        dest.write_bytes(b'data')

    monkeypatch.setattr(ff_boot, '_download', download)
    assert ff_boot._pick_asset('v1', tmp_path).read_bytes() == b'data'
    assert calls == ['https://one/a', 'https://two/a']


def test_download_rejects_short_response_even_if_old_part_has_full_size(tmp_path, monkeypatch):
    dest = tmp_path / 'package.tar'
    dest.with_suffix('.tar.part').write_bytes(b'old data')
    monkeypatch.setattr(ff_boot, '_req', lambda *a, **kw: ff_boot._Resp(200, {}, b'bad'))
    monkeypatch.setattr(ff_boot.time, 'sleep', lambda _: None)
    with pytest.raises(RuntimeError, match='不完整'):
        ff_boot._download('https://example.test/a', dest, 8, False)
    assert not dest.exists()


def test_urllib_head_reads_case_insensitive_headers(monkeypatch):
    monkeypatch.setattr(ff_boot, '_req', lambda *a, **kw: ff_boot._Resp(
        200, {'Content-Length': '42', 'Accept-Ranges': 'bytes'}))
    assert ff_boot._head('https://example.test/a') == (42, True)

# -*- coding: utf-8 -*-
"""PyTorch 安装来源切换（2026-12-03 现场：官方源 10 分钟无输出被反复掐断）。

锁住四件事：
  1. 先走阿里云 pytorch-wheels 镜像，且**钉死版本**（否则 pip 会拿 PyPI 上版本号
     更高的 CPU 版 torch，装完 CUDA 不可用）；
  2. torch 与 torchvision 成对（torch 2.N ↔ torchvision 0.(N+15)），按目录清单配；
  3. 镜像失败/取不到清单 → 回落官方源，错误信息带上原因；
  4. --force-reinstall 之类的补丁参数两种来源都要带上。
"""
from __future__ import annotations

import pytest

from backend import torch_install


SAMPLE = """
<a href="torch-2.14.1%2Bcu126-cp311-cp311-win_amd64.whl">torch</a>
<a href="torch-2.14.1%2Bcu126-cp312-cp312-win_amd64.whl">torch</a>
<a href="torch-2.14.1%2Bcu126-cp311-cp311-manylinux_2_28_x86_64.whl">torch</a>
<a href="torch-2.13.0%2Bcu126-cp311-cp311-win_amd64.whl">torch</a>
<a href="torchvision-0.29.1%2Bcu126-cp311-cp311-win_amd64.whl">tv</a>
<a href="torchvision-0.29.0%2Bcu126-cp311-cp311-win_amd64.whl">tv</a>
<a href="torchvision-0.28.0%2Bcu126-cp311-cp311-win_amd64.whl">tv</a>
"""


class Recorder:
    def __init__(self, fail_first=0):
        self.calls = []
        self.fail_first = fail_first

    def __call__(self, argv):
        self.calls.append(list(argv))
        if len(self.calls) <= self.fail_first:
            raise RuntimeError('依赖安装连续 10 分钟无输出，已停止；请检查网络和安装日志后重试')
        return None


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(torch_install, 'python_tag', lambda python='': 'cp311')
    monkeypatch.setattr(torch_install, '_pypi_index',
                        lambda: 'https://mirrors.aliyun.com/pypi/simple')


def test_wheel_versions_filters_platform_and_abi():
    torch_versions = torch_install.wheel_versions(SAMPLE, 'torch', 'cp311')
    assert torch_versions == ['2.14.1', '2.13.0']          # 只留 win_amd64 + cp311
    assert torch_install.wheel_versions(SAMPLE, 'torch', 'cp312') == ['2.14.1']


def test_pair_uses_torchvision_minor_offset():
    torch_versions = ['2.14.1', '2.13.0']
    vision = ['0.29.1', '0.29.0', '0.28.0', '0.21.0']
    assert torch_install.pair_for(torch_versions, vision) == ('2.14.1', '0.29.1')
    # 没有配套 torchvision 的 torch 版本要跳过，而不是乱配
    assert torch_install.pair_for(['2.14.1', '2.13.0'], ['0.28.0']) == ('2.13.0', '0.28.0')
    assert torch_install.pair_for(['2.14.1'], ['0.21.0']) is None


def test_installs_pinned_versions_from_mirror(monkeypatch):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder()
    source = torch_install.install('py.exe', rec, log=lambda *_: None)
    assert source == 'aliyun-pytorch-wheels'
    argv = rec.calls[0]
    assert 'torch==2.14.1+cu126' in argv and 'torchvision==0.29.1+cu126' in argv
    assert '--find-links' in argv and 'pytorch-wheels/cu126/' in ' '.join(argv)
    assert '--index-url' in argv and 'download.pytorch.org' not in ' '.join(argv)
    assert argv[argv.index('--timeout') + 1] == '20'
    assert argv[argv.index('--retries') + 1] == '1'


def test_falls_back_to_official_when_mirror_fails(monkeypatch):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder(fail_first=1)
    logs = []
    source = torch_install.install('py.exe', rec, log=logs.append)
    assert source == 'pytorch-official'
    assert len(rec.calls) == 2
    joined = ' '.join(rec.calls[1])
    assert '--index-url' in rec.calls[1] and 'download.pytorch.org/whl/cu126' in joined
    assert any('改用 PyTorch 官方源' in line for line in logs)


def test_skips_mirror_when_listing_unavailable(monkeypatch):
    def boom(url, timeout=25):
        raise OSError('no network')

    monkeypatch.setattr(torch_install, '_get', boom)
    rec = Recorder()
    assert torch_install.install('py.exe', rec, log=lambda *_: None) == 'pytorch-official'
    assert len(rec.calls) >= 1 and 'torch' in rec.calls[0]


def test_extra_args_reach_both_sources(monkeypatch):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder(fail_first=1)
    torch_install.install('py.exe', rec, log=lambda *_: None, extra_args=['--force-reinstall'])
    assert all('--force-reinstall' in call for call in rec.calls)


def test_cancelled_mirror_does_not_start_official(monkeypatch):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder(fail_first=1)
    with pytest.raises(RuntimeError):
        torch_install.install('py.exe', rec, log=lambda *_: None, should_abort=lambda: True)
    assert len(rec.calls) == 0   # 取消后不再发起 pip 调用


def test_both_sources_failing_raises_with_reason(monkeypatch):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder(fail_first=99)
    with pytest.raises(RuntimeError, match='PyTorch 安装失败'):
        torch_install.install('py.exe', rec, log=lambda *_: None)


def test_cuda_tag_can_be_overridden(monkeypatch):
    monkeypatch.setenv('FORGEFORM_TORCH_TAG', 'cu128')
    assert torch_install.cuda_tag() == 'cu128'
    monkeypatch.delenv('FORGEFORM_TORCH_TAG')
    assert torch_install.cuda_tag() == 'cu126'


def test_cached_wheels_download_then_install_locally(monkeypatch, tmp_path):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder()
    assert torch_install.install('py.exe', rec, log=lambda *_: None, cache_dir=tmp_path) == 'aliyun-pytorch-wheels'
    assert 'fetch_torch_wheels.py' in ' '.join(rec.calls[0])
    assert any('torch-2.14.1+cu126-cp311-cp311-win_amd64.whl' in a for a in rec.calls[1])
    assert any('torchvision-0.29.1+cu126-cp311-cp311-win_amd64.whl' in a for a in rec.calls[1])


def test_download_failure_falls_back_to_official(monkeypatch, tmp_path):
    monkeypatch.setattr(torch_install, '_get', lambda url, timeout=25: SAMPLE)
    rec = Recorder(fail_first=1)
    assert torch_install.install('py.exe', rec, log=lambda *_: None, cache_dir=tmp_path) == 'pytorch-official'
    assert 'download.pytorch.org' in ' '.join(rec.calls[1])


def test_pick_any_falls_back_to_next_cuda_tag(monkeypatch):
    """2026-12-05：一个 tag 缺轮子时换下一个，而不是直接跳官方源。"""
    seen = []

    def fake_pick(tag="", cp=""):
        seen.append(tag)
        if tag == "cu126":
            return None
        return ("2.5.1", "0.20.1", torch_install.MIRROR.format(tag=tag))

    monkeypatch.setattr(torch_install, "pick", fake_pick)
    hit = torch_install.pick_any("cp311", tags=["cu126", "cu121"])
    assert hit == ("2.5.1", "0.20.1", torch_install.MIRROR.format(tag="cu121"), "cu121")
    assert seen == ["cu126", "cu121"]


def test_pick_any_honours_env_tag(monkeypatch):
    monkeypatch.setenv("FORGEFORM_TORCH_TAG", "cu118")
    assert torch_install.candidate_tags() == ["cu118"]


def test_install_fails_fast_when_official_unreachable(monkeypatch):
    """镜像没命中 + 官方源连不上 → 立刻给出可执行结论，不挂十分钟。"""
    monkeypatch.setattr(torch_install, "pick_any", lambda cp, log=None: None)
    monkeypatch.setattr(torch_install, "probe", lambda url, timeout=3.0: False)
    called = []
    with pytest.raises(RuntimeError) as exc:
        torch_install.install("python", lambda argv: called.append(argv),
                              log=lambda m: None, cache_dir=None)
    assert "官方源连不上" in str(exc.value)
    assert called == []          # 一次 pip 都没跑


def test_diagnose_reports_each_tag(monkeypatch):
    monkeypatch.setattr(torch_install, "pick", lambda tag="", cp="": ("2.14.1", "0.29.1", "m") if tag == "cu126" else None)
    monkeypatch.setattr(torch_install, "probe", lambda url, timeout=3.0: True)
    info = torch_install.diagnose("python")
    assert info["cp"].startswith("cp")
    assert info["mirror"]["cu126"]["ok"] is True
    assert info["mirror"]["cu121"]["ok"] is False
    assert info["official"]["reachable"] is True

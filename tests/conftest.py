# -*- coding: utf-8 -*-
"""pytest 前置：仓库里只提交 ``config.example.json``，第一次运行时得先落一份 ``config.json``。

为什么放在 conftest 里：它在**收集阶段之前**执行。如果放到某个测试里，
就会出现「前面几个用例因为没有配置而红、后面因为配置被别的用例写出来而绿」的
顺序依赖 —— 在开发机上永远看不出来（本地早就有 config.json 了），
在干净的 CI / 别人的机器上第一次跑就是一片红。
"""
import shutil
from pathlib import Path
import pytest

_ROOT = Path(__file__).resolve().parent.parent
_CFG = _ROOT / "config.json"
_EXAMPLE = _ROOT / "config.example.json"

if not _CFG.exists() and _EXAMPLE.exists():
    shutil.copyfile(_EXAMPLE, _CFG)


@pytest.fixture(autouse=True)
def isolated_asset_library(tmp_path, monkeypatch):
    """Tests must not register, delete or reorder the user's asset library."""
    from backend import assets
    root = tmp_path / "assets"
    monkeypatch.setattr(assets, "ASSETS", root)
    monkeypatch.setattr(assets, "INDEX", root / "index.json")
    monkeypatch.setattr(assets, "LOCK", root / ".index.lock")


@pytest.fixture(autouse=True)
def offline_torch_mirror(monkeypatch):
    """默认不让单元测试去阿里云拉 PyTorch 轮子目录（真实 HTTP、慢且不稳）。

    取不到清单时 `torch_install.install()` 会走官方源分支 —— 这正是安装器
    在没有国内镜像时的行为，所以测试仍然覆盖真实分支。
    需要测"镜像优先"的用例自己 monkeypatch `_get` 覆盖回去。
    """
    from backend import torch_install

    def _no_listing(url, timeout=25):
        raise OSError("listing disabled in tests")

    monkeypatch.setattr(torch_install, "_get", _no_listing)

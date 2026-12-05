# -*- coding: utf-8 -*-
"""装 PyTorch：先走国内 wheel 镜像，失败再回官方源（2026-12-03 现场教训）。

为什么不再"直接官方源 pip install"
-----------------------------------
现场（6 GB 笔记本，v3.43.0）：第 1/3 步「基础环境与推理组件」反复被
`依赖安装连续 10 分钟无输出` 掐断，几次都是卡在
`pip install torch --index-url https://download.pytorch.org/whl/cu126`。
国内访问 download.pytorch.org 常常是"能解析、能握手、然后 0 字节"——
pip 既不输出、也不写盘，安装器只能判定卡死。

换法：从**阿里云 pytorch-wheels 镜像**装「指定版本」的 cu126 轮子。
  · 镜像上 torch 2.6–2.14.1 / torchvision 0.21–0.29.1 的 win_amd64 轮子齐全；
  · 必须**钉死版本**：镜像目录是平铺文件（`--find-links`），如果同时给 PyPI，
    pip 会拿 PyPI 上版本号更高但**CPU 版**的 torch —— 装完 `torch.cuda` 不可用；
  · torchvision 与 torch 是成对的（torch 2.N ↔ torchvision 0.(N+15)），
    这里按目录清单自己配对，不猜；
  · 配对/镜像不可用时退回官方源（海外机器仍然走这条）。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

MIRROR = "https://mirrors.aliyun.com/pytorch-wheels/{tag}/"
OFFICIAL = "https://download.pytorch.org/whl/{tag}"
DEFAULT_TAG = "cu126"
# 老驱动 / 镜像缺 tag 时依次退：cu126 → cu124 → cu121 → cu118。
# 之前只试 cu126，取不到就直接跳官方源（国内 0 字节卡 10 分钟）。
CANDIDATE_TAGS = ("cu126", "cu124", "cu121", "cu118")
UA = {"User-Agent": "ForgeForm-TorchInstall/1.0"}


def cuda_tag() -> str:
    """用哪个 CUDA 轮子。可用 FORGEFORM_TORCH_TAG=cu128 覆盖。"""
    return (os.environ.get("FORGEFORM_TORCH_TAG") or DEFAULT_TAG).strip()


def python_tag(python: str = "") -> str:
    """目标解释器的 cp 标签（cp311 / cp312 …）。

    ★ 必须问**目标 python**，不能用本进程的 sys.version_info：
      安装器用系统 python 起，但依赖装进 `<仓库>/.venv` 里，两者版本可能不同。
    """
    exe = python or sys.executable
    code = "import sys;print('cp%d%d' % sys.version_info[:2])"
    try:
        out = subprocess.run([exe, '-c', code], capture_output=True, text=True,
                             timeout=30, encoding='utf-8', errors='replace',
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        tag = (out.stdout or '').strip()
        if re.fullmatch(r'cp\d{3}', tag):
            return tag
    except (OSError, subprocess.SubprocessError):
        pass
    return f"cp{sys.version_info[0]}{sys.version_info[1]}"


def _get(url: str, timeout: float = 25) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode('utf-8', 'ignore')


def wheel_versions(html: str, name: str, cp: str) -> list[str]:
    """目录页里某包的版本（只取本平台 win_amd64 + 本解释器 cp 标签）。

    目录页的链接里 `+` 被转义成 `%2B`，先还原再匹配；本地版本号
    （`+cu126`）由后面的轮子文件名统一加，这里只取 `2.14.1` 这类数字版本。
    """
    from html import unescape
    from urllib.parse import unquote
    # 真实目录页把 `+` 写成 HTML 实体 `&#43;`（少数镜像写 `%2B`），两种都还原
    text = unquote(unescape(html))
    pattern = rf'{name}-([0-9][0-9.]*)(?:\+[^-]+)?-{cp}-{cp}-win_amd64\.whl'
    found = {m.group(1) for m in re.finditer(pattern, text, flags=re.I)}
    return sorted(found, key=_version_key, reverse=True)


def _version_key(text: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r'[.+-]', text) if p)


def pair_for(torch_versions: list[str], vision_versions: list[str],
             torch: str | None = None) -> tuple[str, str] | None:
    """给一个 torch 版本找配套 torchvision（torch 2.N ↔ torchvision 0.(N+15)）。"""
    tv_by_minor = {}
    for ver in vision_versions:
        parts = ver.split('.')
        if len(parts) >= 2 and parts[0] == '0':
            try:
                tv_by_minor.setdefault(int(parts[1]), []).append(ver)
            except ValueError:
                continue
    for ver in ([torch] if torch else torch_versions):
        parts = ver.split('.')
        if len(parts) < 2 or parts[0] != '2':
            continue
        try:
            want = int(parts[1]) + 15
        except ValueError:
            continue
        candidates = tv_by_minor.get(want)
        if candidates:
            return ver, sorted(candidates, key=_version_key, reverse=True)[0]
    return None


def pick(tag: str = "", cp: str = "") -> tuple[str, str, str] | None:
    """返回 (torch 版本, torchvision 版本, 镜像目录)；取不到返回 None。"""
    tag = tag or cuda_tag()
    cp = cp or python_tag()
    url = MIRROR.format(tag=tag)
    try:
        html = _get(url)
    except Exception:
        return None
    torch_versions = wheel_versions(html, 'torch', cp)
    vision_versions = wheel_versions(html, 'torchvision', cp)
    if not torch_versions or not vision_versions:
        return None
    hit = pair_for(torch_versions, vision_versions)
    if not hit:
        return None
    return hit[0], hit[1], url


def candidate_tags() -> list[str]:
    env = (os.environ.get("FORGEFORM_TORCH_TAG") or "").strip()
    if env:
        return [env]
    return list(CANDIDATE_TAGS)


def pick_any(cp: str = "", tags: list[str] | None = None, log=None) -> tuple[str, str, str, str] | None:
    """按顺序试多个 CUDA tag，返回 (torch, vision, 镜像目录, tag)。

    ★ 2026-12-05：现场（另一台电脑）一键安装卡住，根因是只试 cu126：
      取不到就直接跳 download.pytorch.org，而国内那条 0 字节能卡十分钟。
      现在镜像缺 tag / 缺该解释器的轮子时，先换下一个 tag，最后才考虑官方源。
    """
    cp = cp or python_tag()
    for tag in (tags or candidate_tags()):
        hit = pick(tag, cp)
        if hit:
            return hit[0], hit[1], hit[2], tag
        if log:
            log(f'镜像里没找到 {cp} 的 {tag} 轮子，试下一个（{tag} → 下一个）')
    return None


def probe(url: str, timeout: float = 3.0) -> bool:
    """TCP 探测：只判断"能不能连上"，不下载任何字节。"""
    import socket
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if not host:
            return False
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def diagnose(python: str = "") -> dict:
    """给现场排查用：解释器标签、各 tag 的镜像情况、官方源可达性、本地已有轮子。"""
    cp = python_tag(python)
    info: dict = {"python": python or sys.executable, "cp": cp, "mirror": {}, "official": {}}
    for tag in candidate_tags():
        hit = pick(tag, cp)
        info["mirror"][tag] = {"ok": bool(hit),
                               "torch": hit[0] if hit else "", "torchvision": hit[1] if hit else ""}
    tag = candidate_tags()[0]
    official = OFFICIAL.format(tag=tag)
    info["official"] = {"url": official, "reachable": probe(official, 4.0)}
    return info


def _host(url: str) -> str:
    m = re.match(r'https?://([^/]+)', url or '')
    return m.group(1) if m else ''


def _pypi_index() -> str:
    try:
        from . import netcheck
        return netcheck.pick_pypi() or "https://mirrors.aliyun.com/pypi/simple"
    except Exception:
        return "https://mirrors.aliyun.com/pypi/simple"


def install(python: str, command, log=print, extra_args=(), tag: str = "", should_abort=None, cache_dir=None) -> str:
    """装 torch + torchvision；返回实际用的来源名。

    command：安装器的执行器（Studio.command），负责进度/取消/空闲看门狗；
             失败会抛 RuntimeError，这里用来切换到下一个来源。
    """
    tag = tag or cuda_tag()
    extra = list(extra_args or ())
    cp = python_tag(python)

    # 2026-12-05：每个源内部重试 N 次（同一源偶发 403/超时很常见）
    from . import install_retry as _retry
    try:
        from . import config as _cfgmod
        _attempts, _backoff = _retry.retry_config(_cfgmod.load() if hasattr(_cfgmod, "load") else {})
    except Exception:
        _attempts, _backoff = 3, 5.0

    def _run(argv):
        return _retry.retry_call(lambda: command(argv), what='PyTorch 安装',
                                 attempts=_attempts, backoff=_backoff, log=log,
                                 should_abort=should_abort)
    pinned = pick_any(cp, log=log)
    errors: list[str] = []

    if pinned:
        torch_v, vision_v, mirror, tag = pinned
        index = _pypi_index()
        log(f'从阿里云 pytorch-wheels 装 PyTorch {torch_v}+{tag} / torchvision {vision_v}+{tag}'
            f'（{cp} win_amd64，国内镜像，比官方源快）')
        argv = [python, '-m', 'pip', 'install',
                f'torch=={torch_v}+{tag}', f'torchvision=={vision_v}+{tag}',
                '--find-links', mirror, '--index-url', index,
                '--timeout', '20', '--retries', '1', *extra,
                '--trusted-host', _host(mirror), '--trusted-host', _host(index)]
        try:
            if cache_dir is not None:
                cache = Path(cache_dir)
                names = [f'torch-{torch_v}+{tag}-{cp}-{cp}-win_amd64.whl',
                         f'torchvision-{vision_v}+{tag}-{cp}-{cp}-win_amd64.whl']
                helper = Path(__file__).resolve().parent.parent / 'tools' / 'fetch_torch_wheels.py'
                log('正在并行下载 PyTorch 安装包；支持的服务器可断点续传。')
                _run([sys.executable, '-u', str(helper), '--cache', str(cache),
                         '--mirror', mirror, *names])
                argv = [python, '-m', 'pip', 'install', *(str(cache / n) for n in names),
                        '--index-url', index, '--timeout', '20', '--retries', '1',
                        *extra, '--trusted-host', _host(index)]
            _run([a for a in argv if a])
            return 'aliyun-pytorch-wheels'
        except RuntimeError as exc:
            if should_abort and should_abort():
                raise
            log(f'国内镜像没装成（{exc}），改用 PyTorch 官方源重试。')
            errors.append(str(exc))
    else:
        log(f'镜像里没有 {cp} 可用的 CUDA 轮子（试过 {", ".join(candidate_tags())}），'
            f'只能试 PyTorch 官方源。')

    official = OFFICIAL.format(tag=tag)
    if should_abort and should_abort():
        raise RuntimeError('任务已取消，可重试续传')
    # ★ 2026-12-05：官方源在国内经常"能连上但 0 字节"，pip 会安静地挂十分钟。
    #   先做 3 秒 TCP 探测：连不上就直接给结论，别让用户对着进度条干等。
    if not probe(official, 3.0):
        raise RuntimeError(
            f'PyTorch 官方源连不上（{_host(official)}），国内镜像也没有 {cp} 的可用轮子。'
            f'排查：运行 python -m backend.torch_install --check 看具体是哪一环；'
            f'或设置 FORGEFORM_TORCH_TAG=cu121/cu118 再试。')
    argv = [python, '-m', 'pip', 'install', 'torch', 'torchvision', *extra,
            '--index-url', official, '--timeout', '15', '--retries', '0',
            '--trusted-host', _host(official)]
    try:
        _run([a for a in argv if a])
        return 'pytorch-official'
    except RuntimeError as exc:
        errors.append(str(exc))
    raise RuntimeError('PyTorch 安装失败（镜像与官方源都没成功）：' + '；'.join(errors[-2:]))


def _main(argv: list[str]) -> int:
    import json
    if '--check' in argv:
        info = diagnose()
        print(json.dumps(info, ensure_ascii=False, indent=2))
        ok = any(v.get('ok') for v in info['mirror'].values())
        print('结论：' + ('镜像可用' if ok else '镜像不可用，只能走官方源')
              + f"（解释器 {info['cp']}，官方源可达={info['official']['reachable']}）")
        return 0 if ok else 2
    print('用法：python -m backend.torch_install --check')
    return 1


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))

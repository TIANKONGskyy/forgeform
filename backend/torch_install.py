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

# ★★ 2026-12-08：不再无条件"国内镜像优先"。★★
#
#   在这个网络下实测（同一台机器、同一个 torch-2.14.1+cu126 轮子，各跑 2 次）：
#       download.pytorch.org   53–55 MB/s    ← 最快
#       mirror.sjtu.edu.cn     14–39 MB/s
#       mirrors.aliyun.com      0.28 MB/s    ← 原来被当成"快"的那个
#   2.48 GB 的轮子在阿里云上要 148 分钟，在官方源上只要 46 秒。
#   "国内就快"是个**假设**，不同宽带出口差别巨大（这家宽带直连 PyTorch CDN 很好）。
#
#   所以改成**实测选源**：并行各拉一小段（默认 4 MB、最多 4 秒）比速度，
#   谁快用谁；测不动就退回原来的固定顺序。测速结果缓存，同一台机器不重复测。
WHEEL_SOURCES = (
    ("official", "https://download.pytorch.org/whl/{tag}/"),
    ("aliyun", "https://mirrors.aliyun.com/pytorch-wheels/{tag}/"),
    ("sjtu", "https://mirror.sjtu.edu.cn/pytorch-wheels/{tag}/"),
)

_SPEED_CACHE: dict = {}
SPEED_PROBE_BYTES = 4 * 1024 * 1024
SPEED_PROBE_SECONDS = 4.0
DEFAULT_TAG = "cu126"
# 老驱动 / 镜像缺 tag 时依次退：cu126 → cu124 → cu121 → cu118。
# 之前只试 cu126，取不到就直接跳官方源（国内 0 字节卡 10 分钟）。
CANDIDATE_TAGS = ("cu126", "cu124", "cu121", "cu118")
UA = {"User-Agent": "ForgeForm-TorchInstall/1.0"}

# ★★ 2026-12-08：驱动 → 能用的最高 CUDA。★★
#
#   现场（另一台 Windows）：PyTorch 装完 `import torch` 报
#     OSError: [WinError 1114] 动态链接库(DLL)初始化例程失败
#     Error loading "...\torch\lib\c10.dll" or one of its dependencies.
#   然后重装、重试、干净 PATH 全都不管用 —— 因为**根因不是装坏了**：
#   cu126 轮子里的 c10.dll 链的是 CUDA 12.6 运行时，老驱动的
#   nvcuda.dll 提供不了它要的符号，加载器就在初始化阶段直接失败。
#   重装一万次也是同一个结果。
#
#   修法：先问本机驱动支持到哪一档（nvidia-smi 的 "CUDA Version"），
#   在**能用的** tag 里挑最高的一档；驱动读不出来时保持原行为（不动）。
#   CUDA 的向下兼容是单向的：驱动 12.1 只能跑 cu12.1 及更低的轮子。
DRIVER_CUDA_TIERS = ("cu128", "cu126", "cu124", "cu121", "cu118")


def _cuda_num(text: str) -> tuple[int, int]:
    """'12.1' / 'cu126' / 'cu118' → (12, 1) / (12, 6) / (11, 8)。

    ★ 两种写法必须分开解析：
        · 'cu126' 是**紧凑写法**：最后一个数字是次版本 → (12, 6)
        · '12.1'  是**点号写法**：点后面可能是多位 → (12, 1)
      第一版写成 r"(\\d+)(?:\\|)(\\d)?" 这种贪婪式，'126' 被拆成 (126, 0)，
      于是所有 tag 都判成"驱动不够"，把可用轮子全过滤掉（实测踩到）。
    """
    s = (text or "").strip().lower()
    m = re.fullmatch(r"cu(\d+)", s)              # cu126 / cu118 / cu121
    if m:
        digits = m.group(1)                      # '126' / '118'
        if len(digits) >= 2:
            return (int(digits[:-1]), int(digits[-1]))   # 126 -> (12, 6)
        return (int(digits), 0)
    m = re.fullmatch(r"(\d+)\.(\d+)", s)         # 12.1 / 11.8
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return (0, 0)


def driver_cuda() -> tuple[int, int]:
    """本机驱动支持的最高 CUDA（12.6 → (12, 6)；读不到返回 (0, 0)）。"""
    try:
        out = subprocess.run(["nvidia-smi"], capture_output=True, text=True,
                             errors="replace", timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        m = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out.stdout or "")
        if m:
            return (int(m.group(1)), int(m.group(2)))
    except (OSError, subprocess.SubprocessError):
        pass
    return (0, 0)


def tags_for_driver(preferred: tuple[str, ...] | None = None) -> list[str]:
    """把候选 tag 按驱动能力过滤并按新→旧排序。

    例：驱动 CUDA 12.1 → ['cu121', 'cu118']（cu126/cu124 会被加载器拒）。
        驱动读不到   → 原候选顺序（保守：不改行为）。
        没装显卡     → 原候选顺序（CPU 跑，cu 轮子都装得上）。
    """
    base = list(preferred or CANDIDATE_TAGS)
    ver = driver_cuda()
    if ver == (0, 0):
        return base
    ok = []
    for tag in base:
        need = _cuda_num(tag)
        if need and need <= ver:
            ok.append((need, tag))
    if not ok:
        # 驱动老到连 cu118 都跑不了：仍然给最老的一档，让上层报明确错误
        return base[-1:]
    ok.sort(reverse=True)
    return [t for _v, t in ok]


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


def pick(tag: str = "", cp: str = "", mirror_tpl: str = "") -> tuple[str, str, str] | None:
    """返回 (torch 版本, torchvision 版本, 镜像目录)；取不到返回 None。

    mirror_tpl：目录模板（含 {tag}）。默认用阿里云（历史行为）；
    2026-12-08 起支持按源分别查索引 —— 官方源和 sjtu 的目录结构一致，
    但阿里云偶发目录页拉不下来，不能因为一个源挂了就认定"没有轮子"。

    ★ 两种索引格式：
        · 阿里云 pytorch-wheels/{tag}/ 是**扁平目录页**，所有轮子平铺（一次可拉完）
        · download.pytorch.org/whl/{tag}/ 是 **PEP 503 索引**，只列包名子目录，
          轮子清单在 `{tag}/torch/` 这一页。原来只认扁平格式，
          于是官方源永远 pick 不到 → 明明最快的源反而被跳过。
    """
    tag = tag or cuda_tag()
    cp = cp or python_tag()
    url = (mirror_tpl or MIRROR).format(tag=tag)
    try:
        html = _get(url)
    except Exception:
        return None
    torch_versions = wheel_versions(html, 'torch', cp)
    vision_versions = wheel_versions(html, 'torchvision', cp)
    if not torch_versions or not vision_versions:
        # 扁平页里没有 → 按 PEP 503 再各拉一次包页
        try:
            t_html = _get(url.rstrip('/') + '/torch/')
            v_html = _get(url.rstrip('/') + '/torchvision/')
        except Exception:
            return None
        torch_versions = wheel_versions(t_html, 'torch', cp)
        vision_versions = wheel_versions(v_html, 'torchvision', cp)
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
    # 2026-12-08：按本机驱动能力过滤。驱动 12.1 装上 cu126 必然 c10.dll 初始化失败，
    # 而"失败 → 重装 → 再失败"这条路用户根本走不出来。
    return tags_for_driver(CANDIDATE_TAGS)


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


def _measure(url: str, name: str, budget: float, max_bytes: int) -> float:
    """实拉一小段，返回 MB/s；失败返回 0。"""
    import time
    import urllib.request
    t0 = time.time()
    got = 0
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=max(3.0, budget)) as r:
            while got < max_bytes:
                if time.time() - t0 >= budget:
                    break
                chunk = r.read(min(256 * 1024, max_bytes - got))
                if not chunk:
                    break
                got += len(chunk)
    except Exception:
        return 0.0
    dt = max(time.time() - t0, 0.001)
    return got / 1024 / 1024 / dt


def rank_sources(tag: str, cp: str, budget: float = SPEED_PROBE_SECONDS,
                 max_bytes: int = SPEED_PROBE_BYTES, log=None) -> list[tuple[str, str]]:
    """实测各源速度，返回 [(名字, 镜像URL)]，快的在前。

    用**真实轮子地址**测，不用首页 —— 首页快不代表大文件快（CDN 和回源是两回事）。
    并发测，总耗时 ≈ budget，不会把安装前摇拖长。
    测不出来（全 0）就退回原来的固定顺序，保证"最差情况不比以前差"。
    """
    import threading
    whl = f'torch-PROBE-cp{cp[-3:]}-cp{cp[-3:]}-win_amd64.whl'

    # 用一个真实存在的小文件探测：README/索引页不能代表轮子所在 CDN
    hit = pick(tag, cp)
    if not hit:
        return [(n, u.format(tag=tag)) for n, u in WHEEL_SOURCES]
    probe_name = f'torch-{hit[0]}%2B{tag}-{cp}-{cp}-win_amd64.whl'

    results: dict = {}
    key = (tag, cp)
    cached = _SPEED_CACHE.get(key)
    if cached:
        return cached

    def work(name, tpl):
        results[name] = _measure(tpl.format(tag=tag) + probe_name, name, budget, max_bytes)

    threads = [threading.Thread(target=work, args=(n, u), daemon=True)
               for n, u in WHEEL_SOURCES]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=budget + 6)

    ordered = sorted(WHEEL_SOURCES, key=lambda nu: results.get(nu[0], 0.0), reverse=True)
    good = [(n, u.format(tag=tag)) for n, u in ordered
            if results.get(n, 0.0) >= 0.5]
    if not good:
        return [(n, u.format(tag=tag)) for n, u in WHEEL_SOURCES]
    if log:
        desc = '，'.join(f'{n} {results.get(n, 0.0):.1f} MB/s' for n, _u in ordered)
        log(f'下载源实测：{desc}')
    out = [(n, u.format(tag=tag)) for n, u in ordered]
    _SPEED_CACHE[key] = out
    return out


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
    # 2026-12-08：默认 tag 要跟驱动走 —— 原来固定 cu126，老驱动机器装完
    # c10.dll 初始化就失败（WinError 1114），而且"重装"重装的还是同一个 cu126。
    _tags = candidate_tags()
    tag = tag or (_tags[0] if _tags else DEFAULT_TAG)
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
    errors: list[str] = []

    # ★★ 2026-12-08：先在被驱动允许的 tag 里**逐个试国内镜像**，最后才碰官方源。
    #
    #   原来 pick_any() 只取第一个命中（通常 cu126）；那个 tag 装失败了，
    #   就直接跳 download.pytorch.org —— 国内这条经常"能连上但 0 字节"。
    #   结果：明明 cu121/cu118 的镜像就好端端在那儿，用户却卡在官方源上。
    #   现在按 driver_cuda() 过滤后的顺序挨个试，每次失败换下一档。
    tried_tags: list[str] = []
    if should_abort and should_abort():
        raise RuntimeError('任务已取消，可重试续传')
    for _tag in candidate_tags():
        if should_abort and should_abort():
            raise RuntimeError('任务已取消，可重试续传')
        hit = pick(_tag, cp)
        if not hit:
            if log:
                log(f'镜像里没有 {cp} 的 {_tag} 轮子，换下一档。')
            continue
        torch_v, vision_v, _first_mirror = hit
        tag = _tag
        tried_tags.append(_tag)
        index = _pypi_index()
        # ★ 2026-12-08：不再写死阿里云。实测这台机器上
        #   官方源 54 MB/s、阿里云 0.28 MB/s（2.48 GB 差 167 倍）。
        #   先实测再决定从哪拿，测完按快慢逐个降级。
        sources = rank_sources(tag, cp, log=log)
        for src_name, mirror in sources:
            if should_abort and should_abort():
                raise RuntimeError('任务已取消，可重试续传')
            log(f'从 {src_name} 装 PyTorch {torch_v}+{tag} / torchvision {vision_v}+{tag}'
                f'（{cp} win_amd64）')
            target = tag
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
                    log(f'正在从 {src_name} 并行下载 PyTorch 安装包；支持断点续传。')
                    _run([sys.executable, '-u', str(helper), '--cache', str(cache),
                             '--mirror', mirror, *names])
                    argv = [python, '-m', 'pip', 'install', *(str(cache / n) for n in names),
                            '--index-url', index, '--timeout', '20', '--retries', '1',
                            *extra, '--trusted-host', _host(index)]
                _run([a for a in argv if a])
                return f'{src_name}-pytorch-wheels:{target}'
            except RuntimeError as exc:
                if should_abort and should_abort():
                    raise
                log(f'{src_name} 装 {tag} 没成（{exc}），换下一个源。')
                errors.append(str(exc))
                continue

    if not tried_tags:
        log(f'镜像里没有 {cp} 可用的 CUDA 轮子（试过 {", ".join(candidate_tags())}），'
            f'只能试 PyTorch 官方源。')

    official = OFFICIAL.format(tag=tag)
    if should_abort and should_abort():
        raise RuntimeError('任务已取消，可重试续传')
    # ★ 2026-12-05：官方源在国内经常"能连上但 0 字节"，pip 会安静地挂十分钟。
    #   先做 3 秒 TCP 探测：连不上就直接给结论，别让用户对着进度条干等。
    if not probe(official, 3.0):
        raise RuntimeError(
            f'PyTorch 官方源连不上（{_host(official)}）。'
            f'国内镜像的各档 CUDA 轮子也没装成（试过 {", ".join(tried_tags) or "无"}）。'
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

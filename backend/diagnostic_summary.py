"""Local, allowlisted diagnostics. This module never sends data over a network.

Only counts of known conditions are returned: raw log lines, prompts, user paths,
IP addresses, environment variables and credentials are never included.
"""
from __future__ import annotations

import re
from pathlib import Path

MAX_BYTES = 256 * 1024
LOG_NAMES = ('studio-app.log', 'desktop-server.log', 'launcher.log', 'ollama-server.log')
CONDITIONS = (
    ('pip_no_output', re.compile(r'依赖安装.*(?:无新输出|长时间没有输出|连续 10 分钟)', re.I)),
    ('comfy_unreachable', re.compile(r'HTTPConnectionPool\(host=.127\.0\.0\.1., port=8188\).*?(?:10061|Failed to establish)', re.I)),
    ('comfy_invalid_directory', re.compile(r'ComfyUI.*(?:WinError 267|目录名称无效)', re.I)),
    ('model_request_404', re.compile(r'(?:HTTPError|HTTP Error) 404', re.I)),
    ('ollama_bad_model_path', re.compile(r'Error: mkdir .*?(?:cannot find the path|系统找不到)', re.I)),
    ('gpu_thermal_wait', re.compile(r'GPU 超过 .*?等待降温超时', re.I)),
    ('cuda_unavailable', re.compile(r'CUDA 不可用|Torch not compiled with CUDA', re.I)),
)


def summarize_lines(lines) -> dict:
    """Count only known patterns; discard all input text."""
    counts = {}
    for line in lines:
        for key, pattern in CONDITIONS:
            if pattern.search(str(line)):
                counts[key] = counts.get(key, 0) + 1
    return counts


def collect(root: Path) -> dict:
    """Return bounded summaries of known log files under an installation root."""
    root = Path(root).resolve()
    log_dir = root / 'logs'
    report = {'format': 1, 'version': '', 'files_checked': [], 'conditions': {}}
    version = root / 'VERSION'
    try:
        if not version.is_symlink() and version.is_file():
            candidate = version.read_text(encoding='utf-8-sig').strip()
            if re.fullmatch(r'\d+(?:\.\d+){1,3}', candidate):
                report['version'] = candidate
    except (OSError, UnicodeError):
        pass
    if log_dir.is_symlink() or getattr(log_dir, 'is_junction', lambda: False)() or not log_dir.is_dir():
        return report
    for name in LOG_NAMES:
        path = log_dir / name
        try:
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)() or not path.is_file():
                continue
            if not path.resolve().is_relative_to(log_dir.resolve()):
                continue
            with path.open('rb') as stream:
                stream.seek(0, 2)
                stream.seek(max(0, stream.tell() - MAX_BYTES))
                text = stream.read(MAX_BYTES).decode('utf-8', errors='replace')
            report['files_checked'].append(name)
            for key, n in summarize_lines(text.splitlines()).items():
                report['conditions'][key] = report['conditions'].get(key, 0) + n
        except OSError:
            continue
    return report

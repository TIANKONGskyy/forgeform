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
    ('pip_no_output', re.compile(r'依赖安装.*(?:无新输出|长时间没有输出|连续 10 分钟|连续 [\d.]+ 秒无输出)', re.I)),
    ('comfy_unreachable', re.compile(r'HTTPConnectionPool\(host=.127\.0\.0\.1., port=8188\).*?(?:10061|Failed to establish)', re.I)),
    ('comfy_invalid_directory', re.compile(r'ComfyUI.*(?:WinError 267|目录名称无效)', re.I)),
    ('model_request_404', re.compile(r'(?:HTTPError|HTTP Error) 404', re.I)),
    ('ollama_bad_model_path', re.compile(r'Error: mkdir .*?(?:cannot find the path|系统找不到)', re.I)),
    ('gpu_thermal_wait', re.compile(r'GPU 超过 .*?等待降温超时', re.I)),
    ('cuda_unavailable', re.compile(r'CUDA 不可用|Torch not compiled with CUDA', re.I)),
)

STAGES = {'正在创建 Python 运行环境': 'venv', '正在安装应用基础依赖': 'base_dependencies',
          '正在验证应用基础依赖': 'base_verify', '正在安装 PyTorch 与 NVIDIA 推理组件': 'pytorch',
          '正在安装图片模型依赖': 'image_dependencies', '正在安装 Hunyuan3D 建模组件': 'hunyuan',
          '正在确认模型依赖版本': 'model_dependencies', '正在验证 CUDA 与建模组件': 'cuda_verify'}
PACKAGES = ('torchvision', 'torch', 'diffusers', 'transformers', 'accelerate', 'safetensors',
            'sentencepiece', 'rembg', 'gradio', 'fastapi', 'trimesh', 'onnxruntime', 'pymatting',
            'opencv-python', 'numpy', 'scipy', 'pillow', 'hy3dgen')
ERRORS = ('pip_idle_timeout', 'network_timeout', 'network_connection', 'dependency_resolution',
          'disk_full', 'permission_denied', 'cuda_unavailable', 'process_failed')

def installation_snapshot(job):
    """Map live installer state to fixed vocabulary; never return raw strings."""
    job = job if isinstance(job, dict) else {}
    tasks = job.get('install_tasks') or []
    env = next((x for x in tasks if isinstance(x, dict) and x.get('key') == 'environment'), {})
    detail = str(env.get('detail') or '')
    stage = next((code for prefix, code in STAGES.items() if detail.startswith(prefix)), 'unknown')
    state = env.get('state') if env.get('state') in ('waiting','running','done','failed') else 'unknown'
    source = ('aliyun' if stage == 'pytorch' and '阿里云镜像' in detail else
              'official' if stage == 'pytorch' and 'PyTorch 官方源' in detail else 'unknown')
    package = ''
    error = ''
    patterns = (
        ('pip_idle_timeout', r'依赖安装.*(?:连续 10 分钟|长时间没有输出|连续 [\d.]+ 秒无输出)'),
        ('network_timeout', r'(?i)timed out|readtimeout|connecttimeout'),
        ('network_connection', r'(?i)connection (?:refused|reset|aborted)|failed to establish a new connection'),
        ('dependency_resolution', r'(?i)resolutionimpossible|no matching distribution found|cannot install.*conflicting'),
        ('disk_full', r'(?i)no space left on device|磁盘空间不足'),
        ('permission_denied', r'(?i)permission denied|access is denied|拒绝访问'),
        ('cuda_unavailable', r'(?i)CUDA 不可用|Torch not compiled with CUDA'),
        ('process_failed', r'(?i)exit code [1-9]|退出码 [1-9]'),
    )
    for line in list(job.get('logs') or [])[-150:]:
        line = str(line)
        match = re.search(r'(?i)\b(?:collecting|downloading|installing collected packages:)\s+([a-z0-9][a-z0-9_.-]*)', line)
        if match:
            name = match.group(1).lower().replace('_', '-')
            if name in PACKAGES:
                package = name
        for code, pattern in patterns:
            if re.search(pattern, line):
                error = code
                break
    return {'stage': stage, 'state': state, 'package': package, 'last_error': error, 'source': source}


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

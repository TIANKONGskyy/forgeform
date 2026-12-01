"""Generate limited procedural animation on an existing template humanoid GLB."""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path

from .rigging import _validate_glb

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / 'tools' / 'backends' / 'motion' / 'template_motion.py'
_ACTIONS = {'02': 'walk', '08': 'walk', 'walk': 'walk', '09': 'run', 'run': 'run',
            '141': 'wave', 'wave': 'wave', '111': 'bow', '113': 'bow', 'bow': 'bow',
            '77': 'idle', 'idle': 'idle'}


def action_for(value: str) -> str:
    tokens = Path(str(value or '')).stem.lower().split('_')
    explicit = {token for token in tokens if token in {'walk', 'run', 'wave', 'bow', 'idle'}}
    if len(explicit) > 1:
        raise ValueError('动作名称冲突，请选择一个动作')
    if explicit:
        return explicit.pop()
    key = tokens[0]
    if key not in _ACTIONS:
        raise ValueError('不支持这个动作；支持走、跑、挥手、鞠躬和待机')
    return _ACTIONS[key]


def _check_animation(path: Path) -> int:
    _validate_glb(path)
    with path.open('rb') as f:
        f.seek(12)
        size, kind = struct.unpack('<II', f.read(8))
        if kind != 0x4E4F534A or size > 128 * 1024 * 1024:
            raise ValueError('动画文件的 GLB 元数据无效')
        doc = json.loads(f.read(size))
    animations = doc.get('animations') or []
    if not any(a.get('channels') and a.get('samplers') for a in animations):
        raise ValueError('动画文件没有有效动作轨道')
    return len(animations)


def animate(input_path: str, output_dir: str, action: str, *, timeout: int = 180) -> dict:
    src = Path(input_path).resolve()
    if not src.is_file() or src.suffix.lower() != '.glb':
        raise ValueError('请选择已绑人形模板骨架的 GLB 模型')
    try:
        _validate_glb(src)
    except (ValueError, OSError, struct.error, RuntimeError) as exc:
        raise ValueError(f'输入 GLB 没有有效蒙皮骨架：{exc}') from exc
    action = action_for(action)
    blender = os.environ.get('FORGEFORM_BLENDER') or shutil.which('blender') or \
        r'D:\tools\blender\blender-4.2.23-windows-x64\blender.exe'
    if not Path(blender).is_file():
        raise RuntimeError('未找到 Blender；请将 FORGEFORM_BLENDER 指向 blender.exe')
    if not WORKER.is_file():
        raise RuntimeError('缺少人形动作执行器')
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='motion-job-', dir=output) as tmp:
        candidate = Path(tmp) / 'result.glb'
        proc = subprocess.run([str(blender), '-b', '--factory-startup', '--python-exit-code', '1',
                               '--python', str(WORKER), '--', str(src), str(candidate), action],
                              capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        log = (proc.stdout + proc.stderr).decode('utf-8', errors='replace')
        if proc.returncode or not candidate.is_file():
            raise RuntimeError('人形动作生成失败：' + log[-1200:])
        try:
            count = _check_animation(candidate)
        except (ValueError, OSError, struct.error, RuntimeError) as exc:
            raise RuntimeError(f'动画输出校验失败：{exc}') from exc
        target = output / f'motion_{action}_{uuid.uuid4().hex[:12]}.glb'
        shutil.copy2(candidate, target)
    quality = None
    for line in log.splitlines():
        if line.startswith('MOTION_QUALITY '):
            try:
                quality = json.loads(line[len('MOTION_QUALITY '):])
            except ValueError:
                pass
    return {'path': str(target), 'action': action, 'animations': count, 'quality': quality}

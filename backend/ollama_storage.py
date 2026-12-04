"""Choose a usable model directory for an Ollama service started by ForgeForm."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def _writable_directory(path: Path) -> bool:
    try:
        if not path.is_absolute():
            return False
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            return False
        # os.access can claim success on Windows even where ACLs deny writes.
        with tempfile.TemporaryFile(dir=path):
            pass
        return True
    except (OSError, ValueError):
        return False


def service_environment(root, model_root=None, environ=None, log=None):
    """Preserve a valid user path; override invalid paths only for this process.

    The marker keeps resumed installs and a later app launch on the same store.
    No system environment variables or existing model files are changed.
    """
    env = dict(os.environ if environ is None else environ)
    env['OLLAMA_HOST'] = '127.0.0.1:11434'
    env['OLLAMA_NOPRUNE'] = '1'
    raw = env.get('OLLAMA_MODELS', '').strip()
    if not raw:
        home = env.get('USERPROFILE') or env.get('HOME')
        if not home:
            return env
        default_dir = Path(home) / '.ollama' / 'models'
        # A broken Windows junction exists as a directory entry but cannot be
        # traversed. Ollama otherwise inherits it and fails before listening.
        if not os.path.lexists(default_dir):
            return env
        raw = str(default_dir)
    configured = Path(os.path.expandvars(raw)).expanduser()
    if _writable_directory(configured):
        env['OLLAMA_MODELS'] = str(configured)
        return env

    root = Path(root).resolve()
    marker = root / 'runtime' / 'ollama-model-dir.json'
    fallback = None
    try:
        data = json.loads(marker.read_text(encoding='utf-8'))
        if data.get('source') == raw and isinstance(data.get('fallback'), str):
            candidate = Path(data['fallback'])
            if _writable_directory(candidate):
                fallback = candidate
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if fallback is None:
        fallback = Path(model_root or (root / 'models')).expanduser().resolve() / 'ollama'
        if not _writable_directory(fallback):
            raise RuntimeError(f'Ollama 模型目录不可用，且回退目录无法写入：{fallback}')
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=marker.parent,
                                              prefix='.ollama-model-dir-', delete=False) as f:
                tmp = Path(f.name)
                json.dump({'source': raw, 'fallback': str(fallback)}, f, ensure_ascii=False)
            try:
                os.replace(tmp, marker)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError as exc:
            raise RuntimeError(f'无法保存 Ollama 模型目录设置：{exc}') from exc
    env['OLLAMA_MODELS'] = str(fallback)
    if log:
        log(f'Ollama 模型目录不可用：{raw}；本次使用 {fallback}。原目录及模型未修改。')
    return env

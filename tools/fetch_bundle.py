"""Run independent model repository downloads concurrently in one owned process tree."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent.parent
PREFIX = 'FF_PROGRESS_JSON '


def validate_manifest(items: object) -> list[dict]:
    if not isinstance(items, list) or not 1 <= len(items) <= 16:
        raise ValueError('下载清单必须包含 1–16 个模型仓库')
    roots = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('repo'), str) or not item['repo'].strip():
            raise ValueError('下载仓库无效')
        if not isinstance(item.get('dest'), str) or not item['dest'].strip():
            raise ValueError('下载目标无效')
        dest = Path(item['dest']).expanduser().resolve()
        for other in roots:
            if dest == other or dest in other.parents or other in dest.parents:
                raise ValueError('并行下载目标不能相同或互相包含')
        roots.append(dest)
        for key in ('include', 'exclude'):
            values = item.get(key, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError('下载过滤规则无效')
    return items


def run_bundle(items: list[dict], *, workers: int = 2, file_workers: int = 2,
               threads: int = 4, executable: str = sys.executable,
               script: Path = ROOT / 'tools' / 'fetch_model.py') -> int:
    validate_manifest(items)
    if not 1 <= workers <= 4 or not 1 <= file_workers <= 4 or not 1 <= threads <= 16:
        raise ValueError('并发参数必须在 1–4 之间')
    lock = threading.RLock()
    processes: set[subprocess.Popen] = set()
    states = [{'total': None, 'completed': 0, 'failed': 0, 'active': [], 'done': False} for _ in items]

    def publish():
        with lock:
            active = [f"{items[i]['repo']} / {name}"[:512] for i, state in enumerate(states) for name in state['active']][:32]
            progress = {'total': sum(s['total'] or 0 for s in states),
                        'completed': sum(s['completed'] for s in states),
                        'failed': sum(s['failed'] for s in states),
                        'active': active, 'preparing': sum(s['total'] is None and not s['done'] for s in states)}
            print(PREFIX + json.dumps(progress, ensure_ascii=False), flush=True)

    def run_one(index: int) -> bool:
        item = items[index]
        cmd = [executable, '-u', str(script), '--repo', item['repo'], '--dest', item['dest'],
               '--threads', str(threads), '--file-workers', str(file_workers)]
        if item.get('mirror'):
            cmd += ['--mirror', str(item['mirror'])]
        for key in ('include', 'exclude'):
            for pattern in item.get(key, []):
                cmd += ['--' + key, pattern]
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
        try:
            proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            with lock:
                processes.add(proc)
            for line in proc.stdout:
                if line.startswith(PREFIX):
                    try:
                        data = json.loads(line[len(PREFIX):])
                        total = int(data['total']); completed = int(data['completed']); failed = int(data.get('failed', 0))
                        active = data.get('active', [])
                        if (0 <= completed <= total <= 100000 and 0 <= failed <= total and
                                isinstance(active, list) and all(isinstance(n, str) for n in active)):
                            with lock:
                                states[index].update(total=total, completed=completed, failed=failed, active=active[:8])
                            publish()
                            continue
                    except (ValueError, TypeError, KeyError):
                        pass
                with lock:
                    print(f"[{item['repo']}] {line.rstrip()}", flush=True)
            code = proc.wait()
            with lock:
                processes.discard(proc)
                states[index]['done'] = True
                states[index]['active'] = []
                if code and states[index]['failed'] == 0:
                    states[index]['failed'] = 1
                    states[index]['total'] = max(states[index]['total'] or 0,
                                                 states[index]['completed'] + 1)
            publish()
            return code == 0
        except Exception as exc:
            with lock:
                states[index].update(done=True, active=[], failed=1)
                states[index]['total'] = max(states[index]['total'] or 0,
                                             states[index]['completed'] + 1)
                print(f"[{item['repo']}] 无法启动下载：{type(exc).__name__}: {exc}", flush=True)
            publish()
            return False

    def terminate_children(*_):
        with lock:
            for proc in list(processes):
                if proc.poll() is None:
                    proc.terminate()
        raise KeyboardInterrupt

    old_handler = signal.getsignal(signal.SIGTERM)
    old_interrupt = signal.getsignal(signal.SIGINT)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, terminate_children)
        signal.signal(signal.SIGINT, terminate_children)
    try:
        publish()
        with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
            futures = [pool.submit(run_one, i) for i in range(len(items))]
            results = [future.result() for future in as_completed(futures)]
        return 0 if all(results) else 1
    except KeyboardInterrupt:
        with lock:
            for proc in list(processes):
                if proc.poll() is None:
                    proc.terminate()
        print('下载已取消，已完成的文件和可验证的断点会保留。', flush=True)
        return 130
    finally:
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, old_handler)
            signal.signal(signal.SIGINT, old_interrupt)


def main(argv=None):
    parser = argparse.ArgumentParser(description='并行下载独立模型仓库')
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--file-workers', type=int, default=2)
    parser.add_argument('--threads', type=int, default=4)
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding='utf-8'))
        return run_bundle(manifest, workers=args.workers, file_workers=args.file_workers, threads=args.threads)
    except (OSError, ValueError, TypeError) as exc:
        print(f'下载清单错误：{exc}', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

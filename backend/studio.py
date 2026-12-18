"""Graphical local control service. Standard library only: starts before pip installs."""
from __future__ import annotations
import copy
import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import deque
import json
import re
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from functools import wraps
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
PIP_IDLE_TIMEOUT = 600  # seconds with no output; ordinary long downloads may continue
# 2026-12-05: 2.5 GB 的 torch 轮子在慢网/镜像限速时，180 秒没读到新输出就杀掉，
# 反复重试看起来就是「一直卡在那里」。给到 15 分钟，并靠 IO 计数+心跳判活。
PIP_TORCH_IDLE_TIMEOUT = 900
PIP_IDLE_NOTICE = 30
CUDA_VERIFY_TIMEOUT = 180

class CommandFailed(RuntimeError):
    """A failed child command and its bounded, process-local diagnostic output."""
    def __init__(self, code, output_tail):
        super().__init__(f'此步骤失败（退出码 {code}），请查看详细记录并重试')
        self.returncode = code
        self.output_tail = output_tail


_INSTALL_LOCK_STATE = threading.local()


@contextmanager
def _installation_lock(root):
    """Non-blocking per-installation OS lock; the OS releases it on process exit."""
    key = str(Path(root).resolve()).casefold()
    held = getattr(_INSTALL_LOCK_STATE, 'held', set())
    if key in held:
        yield
        return
    lock_dir = Path(root) / 'runtime'
    lock_dir.mkdir(parents=True, exist_ok=True)
    stream = (lock_dir / 'installation-lock.log').open('a+b')
    locked = False
    try:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            raise RuntimeError('另一窗口正在安装或修改配置，请等待完成后重试') from exc
        _INSTALL_LOCK_STATE.held = held | {key}
        yield
    finally:
        if locked:
            _INSTALL_LOCK_STATE.held = held
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def _exclusive_install(fn):
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        with _installation_lock(self.root):
            return fn(self, *args, **kwargs)
    return wrapped


# ── 国内 pip 源 ────────────────────────────────────────────
# 2026-11-13：国内直连 pypi.org 每个包都要等十几秒到几十秒，装 30 多个包
# 能拖到半小时以上。阿里云实测可用（清华源 403 过）。
# 用 `--extra-index-url` 而不是 `--index-url`：主源仍是 PyPI，
# 阿里云只是加速副本；这样阿里云缺包时不会直接失败。
PIP_CN = "https://repo.huaweicloud.com/repository/pypi/simple"  # 2026-12-07 实测最快
# ★ 2026-11-15：不再写死阿里云，改成**当场实测挑一个能用的**。
#   原因是各镜像在不同网络/不同时期差别很大（清华 403 过又恢复、
#   中科大有时最快、腾讯偶尔抽风），写死一个就等于把某一时刻的状态
#   固化成永久假设。netcheck 会把结果缓存 1 小时，不会每次都测。
def _pick_pip_args() -> list[str]:
    try:
        from backend import netcheck
        base = netcheck.pick_pypi() or PIP_CN
    except Exception:
        base = PIP_CN
    host = base.split("//", 1)[-1].split("/", 1)[0]
    # A failed mirror must not block the automatic fallback for several minutes.
    return ["-i", base, "--timeout", "15", "--retries", "1",
            "--trusted-host", host]


PIP_ARGS = _pick_pip_args()
# PyTorch 的来源与版本选择收在 backend/torch_install.py：
# 阿里云 pytorch-wheels 其实**有** cu126 轮子（2026-12-03 实测：torch 2.14.1+cu126 /
# torchvision 0.29.1+cu126，win_amd64 cp310–315 齐全，torch 轮子 2.4 GB）。
# 之前"镜像没有、只能走官方"的判断是错的，结果国内机器每次都在官方源上空转到
# "10 分钟无输出"被掐断。现在先钉版本走镜像，失败再回官方。


def _process_io_bytes(proc):
    """Count process I/O even when pip emits no progress on a redirected pipe."""
    try:
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            class IoCounters(ctypes.Structure):
                _fields_ = [(name, ctypes.c_ulonglong) for name in (
                    'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                    'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]
            query = ctypes.windll.kernel32.GetProcessIoCounters
            query.argtypes = [wintypes.HANDLE, ctypes.POINTER(IoCounters)]
            query.restype = wintypes.BOOL
            counters = IoCounters()
            if query(int(proc._handle), ctypes.byref(counters)):
                return counters.ReadTransferCount + counters.WriteTransferCount + counters.OtherTransferCount
        else:
            fields = {}
            for line in Path(f'/proc/{proc.pid}/io').read_text().splitlines():
                key, value = line.split(':', 1)
                fields[key] = int(value.strip())
            return fields.get('rchar', 0) + fields.get('wchar', 0)
    except (AttributeError, OSError, ValueError, TypeError):
        pass
    return None


def _pip_progress_mode(python, env):
    """Use machine-readable progress when this environment's pip supports it."""
    try:
        result = subprocess.run([python, '-m', 'pip', 'install', '--help'], env=env,
                                capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=10,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        help_text = str(result.stdout or '')
        match = re.search(r'--progress-bar\s+<progress_bar>(.*?)(?:\n\s{2}--|\Z)',
                          help_text, flags=re.S)
        return 'raw' if result.returncode == 0 and match and re.search(r'\braw\b', match.group(1)) else 'on'
    except (OSError, subprocess.TimeoutExpired, TypeError, AttributeError):
        return 'on'


def merge(dst, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            merge(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)
    return dst


def save_config(root, patch):
    target = root / 'config.json'
    source = target if target.exists() else root / 'config.example.json'
    base = json.loads(source.read_text(encoding='utf-8'))
    merge(base, patch)
    if target.exists():
        shutil.copy2(target, root / 'config.json.bak')
    temp = root / 'config.json.tmp'
    temp.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temp, target)
    return base


class Studio:
    def __init__(self, root=ROOT, app_port=7860):
        self.root = Path(root)
        self.app_port = app_port
        self.lock = threading.RLock()
        self.token = secrets.token_urlsafe(32)
        from backend.extreme_mode import ExtremeMode
        self.extreme = ExtremeMode(self)
        self.job = {'status': 'idle', 'label': '准备就绪', 'step': 0, 'total': 0, 'logs': [],
                    # 下载进度：大模型几十分钟起步，只给"第几步"用户会以为卡死
                    'file': '', 'percent': 0.0, 'speed_mbps': 0.0,
                    'downloaded_mb': 0.0, 'size_mb': 0.0,
                    'eta_sec': 0, 'tick': 0.0}
        self.cancelled = threading.Event()
        self.pause_requested = threading.Event()
        self.child = None
        self.children = set()
        self.install_abort = threading.Event()
        self.app = None
        self.attached_workspace = False
        self._launch_lock = threading.Lock()
        self.snapshot = None
        self.plans = {}
        self.model_root = str(self.root / 'models')

    def _install_session_path(self):
        return self.root / 'runtime' / 'install-session.json'

    def _read_install_session(self):
        try:
            path = self._install_session_path()
            if path.stat().st_size > 16384:
                return None
            data = json.loads(path.read_text(encoding='utf-8'))
            if (data.get('version') != 1 or not isinstance(data.get('key'), str)
                    or not data['key'] or not isinstance(data.get('model_root'), str)
                    or not isinstance(data.get('llm', ''), str)):
                return None
            # ★ 2026-12-04：装到一半关窗口/崩溃不会清 session，文件会永远停在
            #   "running"（现场：auto_setup 明明成功了，报告里还写 running，
            #   看起来像卡死）。这里判定"是否还有活着的安装进程"：
            #   · 有 started_at：超过 3 小时算中断
            #   · 有 pid：进程不在了算中断
            #   · 老格式两者都没有：按文件 mtime 超过 2 小时算中断
            if data.get('state') == 'running':
                stale = False
                started = data.get('started_at')
                if isinstance(started, (int, float)):
                    stale = (time.time() - float(started)) > 3 * 3600
                else:
                    try:
                        stale = (time.time() - path.stat().st_mtime) > 2 * 3600
                    except OSError:
                        stale = True
                pid = data.get('pid')
                if not stale and isinstance(pid, int) and pid > 0:
                    try:
                        import psutil
                        stale = not psutil.pid_exists(pid)
                    except Exception:
                        stale = False
                if stale:
                    data['state'] = 'interrupted'
            return data
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def _write_install_session(self, data):
        path = self._install_session_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.install-session-', delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False)
        try:
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def resume_install(self):
        data = self._read_install_session()
        if not data:
            raise ValueError('没有可继续的安装任务')
        def resume():
            requested = str(Path(data['model_root']).expanduser().resolve())
            if not self.plans or str(Path(self.model_root).resolve()) != requested:
                if not self.restore_scan(allow_running=True) or str(Path(self.model_root).resolve()) != requested:
                    self.scan(requested)
            self.install(data['key'], data.get('llm', ''))
        return self.start_job('继续安装方案', resume, kind='install')

    @property
    def python(self):
        candidate = self.root / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        return str(candidate if candidate.exists() else Path(sys.executable))

    def log(self, line):
        with self.lock:
            self.job['logs'] = (self.job['logs'] + [str(line).strip()])[-150:]

    def _task_detail(self, key, detail):
        with self.lock:
            self.job['install_tasks'] = [dict(t, detail=detail) if t.get('key') == key else t
                                         for t in self.job.get('install_tasks', [])]
        self.log(detail)

    # fetch_model.py 每 5% 打一行：
    #   62.5%  2275.4/3643.0 MB   3.08 MB/s  (model.fp16.safetensors)
    # fetch_model.py：  62.5%  2275.4/3643.0 MB   3.08 MB/s  (model.fp16.safetensors)
    _PROGRESS_RE = re.compile(
        r"(\d+(?:\.\d+)?)%\s+([\d.]+)/([\d.]+)\s*MB\s+([\d.]+)\s*MB/s\s+\((.+?)\)")
    # ollama pull：     pulling 8934d96d3f08:  45% ▕███▏  1.2 GB/2.7 GB  5.1 MB/s  1m20s
    _OLLAMA_RE = re.compile(
        r"pulling\s+([0-9a-f]{6,})[^:]*:\s+(\d+)%.*?([\d.]+)\s*([GM])B\s*/\s*([\d.]+)\s*([GM])B"
        r"\s+([\d.]+)\s*([GM])B/s")

    @staticmethod
    def _to_mb(v: float, unit: str) -> float:
        return v * 1024.0 if unit == "G" else v

    def _parse_progress(self, line: str) -> None:
        """把下载器的进度行抽成结构化字段，供前端画进度条与剩余时间。

        两种输出格式都要认：模型走 fetch_model.py，对话模型走 `ollama pull`。
        只认前一种的话，装 LLM 那一步界面会一直停在"正在准备 xxx"不动 —— 实测踩过。
        """
        line = line or ""
        with self.lock:
            self.job['tick'] = time.time()
            prefix = 'FF_PROGRESS_JSON '
            if line.startswith(prefix) and len(line) <= 16384:
                try:
                    data = json.loads(line[len(prefix):])
                    completed, total, failed = (data[k] for k in ('completed', 'total', 'failed'))
                    preparing = data.get('preparing', 0)
                    active = data['active']
                    if (not all(type(v) is int and 0 <= v <= 100000 for v in (completed, total, failed, preparing))
                            or completed > total or failed > total or not isinstance(active, list)
                            or len(active) > 32 or not all(isinstance(x, str) and len(x) <= 512 for x in active)):
                        return
                    self.job.update(download_completed=completed, download_total=total,
                                    download_active=active, download_files=len(active),
                                    download_failed=failed, download_preparing=preparing)
                except (ValueError, TypeError, KeyError):
                    pass
                return
            m = self._PROGRESS_RE.search(line)
            if m:
                pct, done, size, speed, name = m.groups()
                self.job.update(percent=float(pct), downloaded_mb=float(done),
                                size_mb=float(size), speed_mbps=float(speed),
                                file=name.strip())
            else:
                m = self._OLLAMA_RE.search(line)
                if not m:
                    return
                _h, pct, dv, du, sv, su, spv, spu = m.groups()
                done = self._to_mb(float(dv), du)
                size = self._to_mb(float(sv), su)
                speed = self._to_mb(float(spv), spu)
                self.job.update(percent=float(pct), downloaded_mb=done, size_mb=size,
                                speed_mbps=speed, file="(ollama)")
            # 剩余时间：拿剩余量除以当前速度。速度是瞬时值，抖得厉害，夹一下上下限。
            speed = float(self.job.get('speed_mbps') or 0)
            left = float(self.job.get('size_mb') or 0) - float(self.job.get('downloaded_mb') or 0)
            self.job['eta_sec'] = int(left / speed) if speed > 0.05 and left > 0 else 0

    def diagnostic_status(self):
        from backend.diagnostic_client import summary
        with self.lock:
            lines = list(self.job.get('logs', []))
            job = dict(self.job, logs=lines, install_tasks=[dict(t) for t in self.job.get('install_tasks', [])])
        return {'enabled': bool(getattr(self, '_diagnostic_endpoint', '')),
                'endpoint': getattr(self, '_diagnostic_endpoint', ''),
                'summary': summary(self.root, lines, job)}

    def diagnostic_enable(self, data):
        from backend.diagnostic_client import validate_endpoint
        if not data.get('enabled'):
            self._diagnostic_endpoint = ''
            self._diagnostic_token = ''
            return {'ok': True, 'enabled': False}
        endpoint = validate_endpoint(data.get('endpoint', ''))
        token = data.get('token', '')
        if not isinstance(token, str) or not token or len(token) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise ValueError('请输入有效的接收令牌')
        self._diagnostic_endpoint = endpoint
        self._diagnostic_token = token
        return {'ok': True, 'enabled': True}

    def diagnostic_upload(self):
        from backend.diagnostic_client import upload
        endpoint = getattr(self, '_diagnostic_endpoint', '')
        token = getattr(self, '_diagnostic_token', '')
        if not endpoint or not token:
            raise ValueError('请先开启日志分享')
        return upload(endpoint, token, self.diagnostic_status()['summary'])

    def command(self, argv, *, env_overrides=None, timeout=None):
        env = dict(os.environ, PYTHONPATH='', PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
        if env_overrides:
            env.update(env_overrides)
        is_pip = len(argv) >= 4 and argv[1:3] == ['-m', 'pip'] and argv[3] == 'install'
        if is_pip and '--progress-bar' not in argv:
            modes = self.__dict__.setdefault('_pip_progress_modes', {})
            if argv[0] not in modes:
                modes[argv[0]] = _pip_progress_mode(argv[0], env)
            argv = [*argv, '--progress-bar', modes[argv[0]]]
        if len(argv) > 1 and Path(argv[0]).stem.lower() == 'ollama' and argv[1] == 'pull':
            # The application uses the local default service, even if a user
            # has set OLLAMA_HOST for another terminal or remote instance.
            env['OLLAMA_HOST'] = '127.0.0.1:11434'
        # Make cancellation and publishing the owned child atomic: otherwise a
        # cancel between Popen and self.child assignment can miss the process.
        with self.lock:
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise RuntimeError('任务已取消，可重试续传')
            proc = subprocess.Popen(argv, cwd=self.root, env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.child = proc
            self.children.add(proc)
        finished = threading.Event()
        idle_timeout = threading.Event()
        activity = [time.monotonic()]
        idle_limit = (PIP_TORCH_IDLE_TIMEOUT if is_pip and
                      any(re.match(r'^torch(?:vision)?(?:[=<>!~]|$)', str(x), re.I) or
                          re.match(r'^torch(?:vision)?-[^/\\]+\.whl$', Path(str(x)).name, re.I)
                          for x in argv[4:])
                      else PIP_IDLE_TIMEOUT)
        pip_stage = next((t.get('detail', '') for t in self.job.get('install_tasks', [])
                          if t.get('key') == 'environment'), '')
        def watch_pip():
            last_notice = 0
            started = time.monotonic()
            last_heartbeat = started
            last_io = _process_io_bytes(proc)
            last_activity = activity[0]
            while not finished.wait(min(10, max(.05, idle_limit / 4))):
                current_io = _process_io_bytes(proc)
                if current_io is not None and last_io is not None and current_io > last_io:
                    activity[0] = time.monotonic()
                last_io = current_io
                if activity[0] != last_activity:
                    last_notice = 0
                    last_activity = activity[0]
                idle = time.monotonic() - activity[0]
                now = time.monotonic()
                if now - last_heartbeat >= PIP_IDLE_NOTICE:
                    elapsed = int(now - started)
                    self._task_detail('environment', f'{pip_stage or "正在安装依赖"} · 已运行 {elapsed} 秒，等待安装器反馈')
                    last_heartbeat = now
                if idle >= idle_limit:
                    idle_timeout.set()
                    self.log('依赖安装长时间没有输出，正在停止以便重试。')
                    self._stop_children([proc])
                    return
                if idle >= PIP_IDLE_NOTICE and idle - last_notice >= PIP_IDLE_NOTICE:
                    self.log(f'依赖安装仍在处理（已 {int(idle)} 秒无新输出）。')
                    last_notice = idle
        if is_pip:
            threading.Thread(target=watch_pip, daemon=True).start()
        wall_timeout = threading.Event()
        if timeout is not None:
            def watch_validation():
                started = time.monotonic()
                last_notice = started
                while not finished.wait(min(1, max(.05, timeout / 4))):
                    now = time.monotonic()
                    elapsed = now - started
                    if elapsed >= timeout:
                        wall_timeout.set()
                        self.log(f'CUDA 与建模组件验证超过 {timeout:g} 秒，正在停止；请查看日志并检查显卡驱动和 PyTorch。')
                        self._stop_children([proc])
                        return
                    if now - last_notice >= 15:
                        self._task_detail('environment', f'正在验证 CUDA 与建模组件 · 已运行 {int(elapsed)} 秒')
                        last_notice = now
            threading.Thread(target=watch_validation, daemon=True).start()
        last_pip_progress_log = 0.0
        output_tail = deque(maxlen=40)
        try:
            for line in proc.stdout:
                output_tail.append(line[-2048:])
                activity[0] = time.monotonic()
                raw = re.fullmatch(r'Progress\s+(\d+)\s+of\s+(\d+)\s*', line) if is_pip else None
                if raw:
                    done, total = map(int, raw.groups())
                    now = time.monotonic()
                    if now - last_pip_progress_log >= 2 or (total and done >= total):
                        amount = f'{done / 1048576:.1f} / {total / 1048576:.1f} MB' if total else f'{done / 1048576:.1f} MB'
                        self._task_detail('environment', f'{pip_stage or "正在下载依赖"} · {amount}')
                        last_pip_progress_log = now
                    continue
                self._parse_progress(line)
                self.log(line)
            code = proc.wait()
        finally:
            finished.set()
            with self.lock:
                self.children.discard(proc)
                if self.child is proc:
                    self.child = None
        if self.cancelled.is_set():
            raise RuntimeError('任务已取消，可重试续传')
        if self.install_abort.is_set():
            raise RuntimeError('任务已取消，可重试续传')
        if wall_timeout.is_set():
            raise RuntimeError(f'CUDA 与建模组件验证超时（{timeout:g} 秒），请检查详细日志后重试')
        if idle_timeout.is_set():
            raise RuntimeError(f'依赖安装连续 {idle_limit} 秒无输出且无可观察读写，已停止；请检查网络和安装日志后重试')
        if code:
            raise CommandFailed(code, ''.join(output_tail))

    def start_job(self, label, fn, kind='', install_intent=None):
        with self.lock:
            if self.job['status'] in ('running', 'cancelling', 'pausing'):
                raise ValueError('已有任务运行，请等待完成或取消')
            if install_intent is not None:
                key, llm = install_intent
                if not isinstance(key, str) or not key or not isinstance(llm, str):
                    raise ValueError('安装方案无效')
                self._write_install_session({'version': 1, 'key': key, 'llm': llm,
                                             'model_root': self.model_root, 'state': 'running'})
            # 注意：这里必须无条件清掉上一步的取消标记 —— 用户"取消后再点检测/安装"
            # 是正常操作，如果留着标记，新任务会被当成已取消而不执行
            # （2026-11-27 实测：加了"取消先到就不启动"的守卫后，C 区「检测环境」
            #   直接变成 job=cancelled 不干活，属于回归，已撤回）。
            self.cancelled.clear()
            self.pause_requested.clear()
            self.install_abort.clear()
            self.job = {'status': 'running', 'kind': kind, 'label': label, 'step': 0, 'total': 0, 'logs': [],
                        'file': '', 'percent': 0.0, 'speed_mbps': 0.0,
                        'downloaded_mb': 0.0, 'size_mb': 0.0}
        def run():
            error = None
            try:
                fn()
            except Exception as exc:
                error = exc
                self.log(str(exc))
            finally:
                with self.lock:
                    status = ('paused' if self.pause_requested.is_set() else 'cancelled' if self.cancelled.is_set()
                              else 'failed' if error else 'done')
                    if kind == 'install':
                        session = self._read_install_session()
                        if session:
                            try:
                                if status in ('done', 'cancelled'):
                                    self._install_session_path().unlink(missing_ok=True)
                                else:
                                    session['state'] = status
                                    self._write_install_session(session)
                            except OSError as exc:
                                self.log('安装恢复记录更新失败：' + str(exc))
                    self.job['status'] = status
                    self.job['label'] = (str(error) if status == 'failed' else
                        {'paused': '已暂停，可继续安装', 'cancelled': '已取消', 'done': '已完成'}[status])
        threading.Thread(target=run, daemon=True).start()
        return {'ok': True}

    def cancel(self):
        with self.lock:
            self.cancelled.set()
            children = list(self.children)
            if self.job.get('status') == 'running':
                # Codex 2026-12-02：统一标 cancelling —— 新任务会被挡住，
                # 等工作线程自己退出后由 run() 翻成 cancelled（避免两个任务同时写文件）。
                self.job['status'] = 'cancelling'
                self.job['label'] = '正在取消'
                self.log('正在取消任务，等待工作线程退出')
        self._stop_children(children)
        return {'ok': True}

    def pause(self):
        with self.lock:
            if self.job.get('status') != 'running' or self.job.get('kind') != 'install':
                raise ValueError('当前没有可暂停的安装任务')
            self.pause_requested.set()
            self.cancelled.set()
            self.job['status'] = 'pausing'
            self.job['label'] = '正在暂停，等待下载退出'
            children = list(self.children)
        self._stop_children(children)
        return {'ok': True}

    def shutdown(self):
        try:
            self.extreme.restore()
        except (OSError, RuntimeError) as exc:
            self._extreme_recovery_failed(exc)
            try:
                if os.name == 'nt':
                    import ctypes
                    ctypes.windll.user32.MessageBoxW(
                        0,
                        '极致模式未能完全恢复：' + str(exc)[:200] +
                        '\n请重开铸想后退出极致模式，或重启 Windows。',
                        '铸想 ForgeForm', 0x10)
            except (AttributeError, OSError):
                pass
        with self.lock:
            resumable = self.job.get('status') == 'running' and self.job.get('kind') == 'install'
        if resumable:
            return self.pause()
        return self.cancel()

    def _extreme_recovery_failed(self, exc):
        """Keep a durable breadcrumb; silence here would hide stopped services."""
        msg = f'{time.strftime("%Y-%m-%d %H:%M:%S")} extreme restore failed: {type(exc).__name__}: {exc}'
        try:
            self.log('极致模式恢复失败：' + str(exc)[:200])
        except Exception:
            pass
        try:
            base = Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'ForgeForm'
            base.mkdir(parents=True, exist_ok=True)
            with open(base / 'extreme-recovery.log', 'a', encoding='utf-8') as fh:
                fh.write(msg + '\n')
        except OSError:
            pass

    def _stop_children(self, children=None):
        with self.lock:
            children = list(self.children) if children is None else children
        for child in children:
            if child.poll() is not None:
                continue
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'], capture_output=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            else:
                child.terminate()

    def scan(self, model_root=''):
        from backend.backends.detect import probe_all, probe_local_diffusers, guess_comfy_dir, _SCAN_CACHE, inspect_configured
        from backend.backends.recommend import probe_hardware, summarize_assets, build_profiles, pick_default, list_llm_choices, inspect_comfy_reuse
        if model_root:
            self.model_root = str(Path(model_root).expanduser().resolve())
        config = self.config()
        comfy = config.get('paths', {}).get('comfyui', '')
        if not comfy or '${' in comfy:
            # 配置里写的是占位符（或压根没写）→ 自动找
            comfy = guess_comfy_dir()
            if comfy:
                self.log(f'自动找到 ComfyUI: {comfy}')
        # A user-initiated rescan must reflect weights installed or removed since the last scan.
        if comfy:
            _SCAN_CACHE.pop(str(Path(comfy).resolve()).lower(), None)
        fws = probe_all(comfy_dir=comfy or None)
        local = probe_local_diffusers([self.model_root])
        fws = [local if f.key == "diffusers" else f for f in fws]
        hardware = probe_hardware(self.model_root)
        assets = summarize_assets(fws)
        if assets.get('comfyui') and assets.get('comfyui_3d'):
            assets['comfyui_reuse_ready'], assets['comfyui_reuse_reason'] = inspect_comfy_reuse(comfy, config, fws)
        profiles = build_profiles(hardware, assets, self.model_root)
        self.plans = {p.key: p for p in profiles}
        default = pick_default(profiles)
        self.snapshot = {'hardware': hardware.to_dict(), 'frameworks': [f.to_dict() for f in fws],
            'profiles': [p.to_dict() for p in profiles], 'default': default.key if default and default.fits else '',
            'configured': inspect_configured(config),
            'model_root': self.model_root, 'llm_choices': list_llm_choices(hardware.vram_gb, hardware.ram_gb), 'scanned_at': time.time()}
        self._save_scan_cache()
        self.log('环境扫描完成，不加载模型')

    def _scan_cache_path(self):
        return self.root / 'runtime' / 'scan-cache.json'

    def _app_version(self):
        try:
            return (self.root / 'VERSION').read_text(encoding='utf-8-sig').strip()
        except OSError:
            return ''

    def _save_scan_cache(self):
        path = self._scan_cache_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {'schema': 1, 'version': self._app_version(), 'snapshot': self.snapshot}
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                             prefix='.scan-', delete=False) as f:
                tmp = Path(f.name)
                json.dump(payload, f, ensure_ascii=False)
            try:
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        except (OSError, TypeError, ValueError):
            self.log('扫描缓存未能保存，下次可重新检测。')

    def restore_scan(self, allow_running=False):
        """Restore expensive discovery, refresh volatile hardware and service state."""
        from backend.backends.detect import Framework, probe_ollama, probe_openai_compat, _get_json, inspect_configured
        from backend.backends.recommend import (probe_hardware, summarize_assets,
                                                build_profiles, pick_default, list_llm_choices, inspect_comfy_reuse)
        from urllib.parse import urlsplit
        try:
            path = self._scan_cache_path()
            if path.stat().st_size > 2_000_000:
                return False
            payload = json.loads(path.read_text(encoding='utf-8'))
            if payload.get('schema') != 1 or payload.get('version') != self._app_version():
                return False
            cached = payload['snapshot']
            root = str(Path(cached['model_root']).expanduser().resolve())
            frameworks = []
            for row in cached['frameworks']:
                f = Framework(key=row['key'], label=row['label'], alive=bool(row['alive']),
                    url=row.get('url', ''), models=row.get('models', []), caps=set(row.get('caps', [])),
                    detail=row.get('detail', ''), note=row.get('note', ''))
                parsed = urlsplit(f.url)
                if parsed.hostname in ('localhost', '127.0.0.1') and parsed.port:
                    if f.key == 'ollama':
                        f = probe_ollama(parsed.hostname, parsed.port)
                    elif f.key.startswith(('llama', 'lmstudio', 'vllm')):
                        f = probe_openai_compat(f.key, f.label, parsed.hostname, parsed.port)
                    elif f.key.startswith('comfyui'):
                        try:
                            _get_json(f.url.rstrip('/') + '/system_stats', timeout=1)
                        except Exception:
                            f.alive = False
                            f.caps = set()
                frameworks.append(f)
            hardware = probe_hardware(root, include_cuda=False)
            for field in ('driver_version', 'cuda_driver_max', 'cuda_toolkit'):
                setattr(hardware, field, str(cached.get('hardware', {}).get(field, '')))
            config = self.config()
            assets = summarize_assets(frameworks)
            comfy = config.get('paths', {}).get('comfyui', '')
            if assets.get('comfyui') and assets.get('comfyui_3d') and comfy and '${' not in comfy:
                assets['comfyui_reuse_ready'], assets['comfyui_reuse_reason'] = inspect_comfy_reuse(comfy, config, frameworks)
            plans = build_profiles(hardware, assets, root)
            default = pick_default(plans)
            with self.lock:
                # A manual scan or model-root change that started while refreshing wins.
                if self.snapshot is not None or (self.job.get('status') != 'idle' and not allow_running):
                    return False
                self.model_root = root
                self.plans = {p.key: p for p in plans}
                self.snapshot = {'hardware': hardware.to_dict(), 'frameworks': [f.to_dict() for f in frameworks],
                    'profiles': [p.to_dict() for p in plans], 'default': default.key if default and default.fits else '',
                    'configured': inspect_configured(config), 'model_root': root,
                    'llm_choices': list_llm_choices(hardware.vram_gb, hardware.ram_gb),
                    'scanned_at': time.time(), 'cached': True, 'full_scanned_at': cached.get('scanned_at')}
            self.log('已复用上次检测结果，并刷新当前资源与服务状态。')
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False

    def config(self):
        p = self.root / 'config.json'
        return json.loads((p if p.exists() else self.root / 'config.example.json').read_text(encoding='utf-8-sig'))

    def version_check(self):
        from tools.bootstrap import check_update
        return check_update()

    def memory_cleanup_status(self):
        return {'enabled': bool(self.config().get('runtime', {}).get('auto_cleanup', False))}

    @_exclusive_install
    def set_memory_cleanup(self, data):
        enabled = data.get('enabled')
        if type(enabled) is not bool:
            raise ValueError('请选择开启或关闭')
        save_config(self.root, {'runtime': {'auto_cleanup': enabled}})
        return {'ok': True, 'enabled': enabled,
                'message': '设置已保存，重新打开铸想后生效。'}

    def _stop_app_for_update(self) -> bool:
        """更新前自动关掉创作空间（先 terminate 后 kill），返回它本来是否在跑。"""
        proc = getattr(self, 'app', None)
        if not (proc and proc.poll() is None):
            return False
        self.log('正在关闭创作空间以便更新…')
        try:
            proc.terminate()
        except OSError:
            pass
        for _ in range(20):
            if proc.poll() is not None:
                break
            time.sleep(0.25)
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        self.app = None
        return True

    @_exclusive_install
    def version_update(self):
        was_running = self._stop_app_for_update()
        self.log('正在下载并安装更新…')
        code = ('import json,sys; from tools.bootstrap import auto_update; '
                'r=auto_update(quiet=True,ignore_pin=True); print(json.dumps(r,ensure_ascii=False),flush=True); '
                'sys.exit(0 if r.get("ok") else 1)')
        try:
            self.command([sys.executable, '-u', '-c', code])
        except Exception:
            if was_running:
                self.log('更新失败，正在把创作空间重新打开…')
                try:
                    self.launch()
                except Exception as exc:
                    self.log('重开创作空间失败：' + str(exc))
            raise
        self.log('更新完成，正在用新版本重新打开创作空间…')
        try:
            self.launch()
            self.log('创作空间已重新打开。')
        except Exception as exc:
            self.log('重开创作空间失败：' + str(exc))

    @_exclusive_install
    def runtime_install(self):
        venv = self.root / '.venv'
        # A failed repair must never leave an old success marker behind.
        (venv / '.deps-ok').unlink(missing_ok=True)
        if not (venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')).exists():
            self._task_detail('environment', '正在创建 Python 运行环境')
            self.command([sys.executable, '-m', 'venv', str(venv)])
        # Retry the official index if the selected mirror fails; cancellation
        # must stop immediately rather than start another installation.
        requirements = [self.python, '-m', 'pip', 'install', '-r',
                        str(self.root / 'requirements.txt')]
        try:
            self._task_detail('environment', '正在安装应用基础依赖')
            self.command([*requirements, *PIP_ARGS])
        except RuntimeError:
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise
            self.log('镜像安装失败，改用 PyPI 官方源重试。')
            self.command([*requirements, '--index-url', 'https://pypi.org/simple',
                          '--timeout', '30', '--retries', '2'])
        self._task_detail('environment', '正在验证应用基础依赖')
        self.command([self.python, '-c', 'import gradio,fastapi,trimesh; print("基础环境验证通过")'])
        self._task_detail('environment', '正在准备轻量主体分离模型')
        try:
            self.command([self.python, '-u', str(self.root / 'tools' / 'fetch_foreground.py')])
        except RuntimeError:
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise
            self.log('轻量主体分离模型暂不可用，图片会保留原图；稍后可重试安装。')
        (venv / '.deps-ok').touch()

    def _install_prerequisites(self, serial_items):
        for i, item in enumerate(serial_items):
            self.log('正在准备 ' + item.repo)
            if item.kind == 'framework':
                if item.plugin_id == 'xingshu':
                    self.log('准备星枢引擎（llama.cpp，CUDA/Vulkan 自动选择）')
                    self.command([self.python, '-u', str(self.root / 'tools/fetch_xingshu.py'),
                                  '--engine-only', '--no-verify'])
                elif item.plugin_id == 'ollama':
                    if not self._find_ollama():
                        self.log('准备 Ollama 无界面后台运行时；下载源支持文件标识时可续传。')
                        self.command([sys.executable, '-u', str(self.root / 'tools/fetch_ollama_runtime.py'),
                                      '--cache', str(self.root / 'runtime' / 'downloads'),
                                      '--dest', str(self.root / 'runtime' / 'ollama')])
                        if not self._wait_for_ollama_exe():
                            raise RuntimeError('Ollama 运行时安装未完成，请检查日志后重试')
                elif item.plugin_id == 'pydeps':
                    self._task_detail('environment', '正在安装 PyTorch 与 NVIDIA 推理组件')
                    # pip considers an existing CPU-only torch to satisfy the
                    # requirement, even when the CUDA wheel index is selected.
                    # Replace it deliberately; otherwise the final GPU check fails.
                    torch_options = []
                    try:
                        probe = subprocess.run([self.python, '-c',
                            'import torch; import importlib.metadata as m\n'
                            'print("CUDA_BUILD=" + str(torch.version.cuda or ""))\n'
                            'try: print("VISION_BUILD=" + m.version("torchvision"))\n'
                            'except m.PackageNotFoundError: pass'],
                            cwd=self.root, env=dict(os.environ, PYTHONPATH='', PYTHONUTF8='1'),
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                        if getattr(probe, 'returncode', 1) == 0 and 'CUDA_BUILD=' in probe.stdout:
                            build = (probe.stdout.split('CUDA_BUILD=', 1)[1].splitlines() or [''])[0].strip()
                            vision = probe.stdout.partition('VISION_BUILD=')[2].splitlines()
                            if not build or (vision and '+cpu' in vision[0].lower()):
                                torch_options = ['--force-reinstall']
                                self.log('检测到 CPU 版 PyTorch 组件，正在更换为 NVIDIA CUDA 版。')
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                    # ★ 2026-12-03：不再直接 `pip install --index-url download.pytorch.org`。
                    #   现场（6 GB 笔记本）这一步反复被"10 分钟无输出"掐断：国内到
                    #   pytorch 官方源常常 0 字节卡住。改成先钉版本走阿里云
                    #   pytorch-wheels 镜像，失败再回官方（见 backend/torch_install.py）。
                    from backend import torch_install as _torch
                    def torch_log(message):
                        if message.startswith('从阿里云 pytorch-wheels'):
                            self._task_detail('environment', '正在安装 PyTorch 与 NVIDIA 推理组件 · 阿里云镜像')
                        elif '官方源' in message:
                            self._task_detail('environment', '正在安装 PyTorch 与 NVIDIA 推理组件 · PyTorch 官方源')
                        self.log(message)
                    self._torch_source = _torch.install(
                        self.python, self.command, torch_log, extra_args=torch_options,
                        should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set(),
                        cache_dir=self.root / 'runtime' / 'downloads' / 'pytorch')
                    self.log(f'PyTorch 来源：{self._torch_source}')
                    self._task_detail('environment', '正在安装图片模型依赖')
                    self._pip_install_with_fallback(['diffusers', 'transformers==5.14.1',
                                                     'accelerate', 'safetensors', 'sentencepiece'])
                    # 2026-11-13: GitHub direct often stalls at 0 bytes in China (laptop users
                    # reported "stuck forever"). gh-proxy returns 200 in testing; fall back
                    # to direct only if the proxy fails.
                    # 2026-12-05（退出码 1 现场）：hy3dgen 不再让 pip 拖一堆
                    #   可选依赖（rembg/onnxruntime/gradio/fastapi）——它们在新版 Python 上
                    #   经常没有预编译轮子，一开始编译就是 exit code 1。
                    #   先 --no-deps 装包本身，再装一份**建模真正用得到**的依赖。
                    # 2026-12-05 现场：gh-proxy 与 github 直连都返回 403（限流/封锁）。
                    #   hy3dgen 2.0.2 本身在 PyPI（含 wheel），国内镜像就有 —— 优先走它，
                    #   不再依赖 GitHub 压缩包。
                    _hy_pkg = ['hy3dgen==2.0.2']
                    _hy_urls = [
                        'https://gh-proxy.com/https://github.com/Tencent-Hunyuan/Hunyuan3D-2/archive/refs/heads/main.zip',
                        'https://ghfast.top/https://github.com/Tencent-Hunyuan/Hunyuan3D-2/archive/refs/heads/main.zip',
                        'https://codeload.github.com/Tencent-Hunyuan/Hunyuan3D-2/zip/refs/heads/main',
                        'https://github.com/Tencent-Hunyuan/Hunyuan3D-2/archive/refs/heads/main.zip',
                    ]
                    self._task_detail('environment', '正在安装 Hunyuan3D 建模组件')
                    from backend import install_retry as _retry
                    _attempts, _backoff = _retry.retry_config(self.config)
                    _sources = [('PyPI 镜像',
                                 lambda: self.command([self.python, '-m', 'pip', 'install',
                                                       '--no-deps', *_hy_pkg, *PIP_ARGS]))]
                    for _url in _hy_urls:
                        _host = _url.split('/')[2]
                        _sources.append((_host, (lambda u=_url: self.command(
                            [self.python, '-m', 'pip', 'install', '--no-deps', u, *PIP_ARGS]))))
                    _ok_name, _ = _retry.try_sources(
                        _sources, what='安装 hy3dgen',
                        attempts=_attempts, backoff=_backoff, log=self.log,
                        should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set(),
                        sleep=time.sleep)
                    self.log(f'hy3dgen 来源：{_ok_name}')
                    # 2026-12-05 实测：``hy3dgen.shapegen`` 的顶层 import 需要
                    #   trimesh（pipelines.py）与 scikit-image（surface_extractors），
                    #   它们原本靠 rembg 间接带进来；--no-deps 之后必须显式装。
                    _hy_deps = ['omegaconf', 'einops', 'pygltflib', 'opencv-python', 'pymeshlab',
                                'xatlas', 'ninja', 'pybind11', 'tqdm', 'trimesh', 'scikit-image', 'uvicorn']
                    try:
                        self.command([self.python, '-m', 'pip', 'install', *_hy_deps,
                                      '--only-binary=:all:', *PIP_ARGS])
                    except RuntimeError:
                        # 没有对应 Python 版本的预编译包 → 只装建模必需的，
                        # 不让整个安装因一个可选依赖而失败。
                        self.log('部分可选依赖没有对应 Python 版本的预编译包，'
                                 '只装建模必需部分（pymeshlab/xatlas 可后补）。')
                        self.command([self.python, '-m', 'pip', 'install',
                                      'omegaconf', 'einops', 'pygltflib', 'opencv-python',
                                      'ninja', 'pybind11', 'tqdm', 'trimesh', 'scikit-image', 'uvicorn',
                                      *PIP_ARGS])
                    # The upstream package can change transitive dependencies. Restore
                    # the DINOv2 implementation verified with Hunyuan3D 2mini.
                    self._task_detail('environment', '正在确认模型依赖版本')
                    self._pip_install_with_fallback(['transformers==5.14.1'])
                    self._task_detail('environment', '正在验证 CUDA 与建模组件')
                    self._verify_torch_runtime()
                else:
                    raise ValueError('不支持的框架安装步骤：' + item.plugin_id)
            elif item.kind == 'llm':
                exe = self._ensure_ollama()
                self.command([exe, 'pull', item.repo])


    def _verify_torch_runtime(self) -> None:
        """Validate the actual CUDA/model imports, repairing recognized DLL failures."""
        code = ('import torch, torchvision; '
                'from hy3dgen.shapegen import Hunyuan3DDiTFlowMatchingPipeline; '
                'assert torch.version.cuda and torch.cuda.is_available(), "CUDA 不可用，请检查 NVIDIA 显卡驱动和 PyTorch 版本"; '
                'x=torch.ones(1, device="cuda"); assert x.is_cuda; '
                'print("CUDA 运算验证通过：" + torch.cuda.get_device_name(0), flush=True)')
        args = [self.python, '-c', code]
        try:
            self.command(args, timeout=CUDA_VERIFY_TIMEOUT)
            return
        except CommandFailed as exc:
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise
            detail = (str(exc) + '\n' + exc.output_tail).lower()
            if '1114' not in detail and 'c10.dll' not in detail:
                raise
        self.log('PyTorch 加载失败（c10.dll / WinError 1114），正在诊断…')
        from backend import torch_doctor as _doc
        self._task_detail('environment', '正在诊断 PyTorch 与系统运行库')
        info = _doc.diagnose(self.python, should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set())
        self.log('现场：' + _doc.summary(info))
        if self.cancelled.is_set() or self.install_abort.is_set():
            raise RuntimeError('任务已取消，可重试续传')
        if _doc.retry_clean_env(self.python, should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set()):
            # Verify the actual CUDA/model imports in precisely the diagnostic PATH.
            clean = {'PATH': os.environ.get('SystemRoot', r'C:\Windows') + r'\System32',
                     'PYTHONPATH': '', 'PYTHONHOME': ''}
            try:
                self.command(args, env_overrides=clean, timeout=CUDA_VERIFY_TIMEOUT)
            except CommandFailed:
                if self.cancelled.is_set() or self.install_abort.is_set():
                    raise
                self.log('干净环境的完整 CUDA 与建模验证仍失败，继续检查运行库和 PyTorch 安装；详情见上方记录。')
            else:
                # The app still inherits the original environment; do not claim repair.
                raise RuntimeError('干净环境下 CUDA 验证通过，但当前 PATH 可能存在 DLL 冲突；请清理冲突环境后重新启动铸想并重试。')
        if self.cancelled.is_set() or self.install_abort.is_set():
            raise RuntimeError('任务已取消，可重试续传')
        if not (info['vcruntime'] and info['msvcp']):
            if _doc.try_vcruntime_repair(self.log):
                self.command(args, timeout=CUDA_VERIFY_TIMEOUT)
                self.log('VC++ 运行库已补齐，CUDA 与建模组件验证通过。')
                return
        # ★★ 2026-12-08：先判"驱动带不带得动这个轮子"，再谈重装。★★
        #
        #   现场：装完 torch 直接 c10.dll 初始化失败，安装器走"重装"分支 →
        #   又装回同一个 cu126 → 再失败，用户看着进度条转圈但没有出路。
        #   根因是 cu 版本高于驱动，重装解决不了。这里先识别，直接换低一档的轮子。
        _mismatch = _doc.cuda_mismatch_reason(info)
        if _mismatch:
            self.log('原因定位：' + _mismatch)
            self._task_detail('environment', '显卡驱动版本较低，正在换用匹配的 PyTorch')
            from backend import torch_install as _ti
            _tags = _ti.tags_for_driver()
            if not _tags:
                raise RuntimeError(_mismatch + ' 请在 NVIDIA 官网更新显卡驱动后重试。')
            for _tag in _tags:
                if self.cancelled.is_set() or self.install_abort.is_set():
                    raise RuntimeError('任务已取消，可重试续传')
                try:
                    self.log(f'改用 {_tag} 轮子重装 PyTorch（匹配本机驱动 CUDA {info["driver_cuda"]}）')
                    _ti.install(self.python, self.command, lambda m: self.log(str(m)),
                                extra_args=['--force-reinstall'], tag=_tag,
                                should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set())
                    self.command(args, timeout=CUDA_VERIFY_TIMEOUT)
                    self.log(f'PyTorch 已换成 {_tag}，CUDA 与建模组件验证通过。')
                    return
                except CommandFailed:
                    if self.cancelled.is_set() or self.install_abort.is_set():
                        raise
                    self.log(f'{_tag} 装上后仍未通过验证，试下一档。')
                    continue
            raise RuntimeError(_mismatch + ' 已试过所有匹配的 CUDA 版本仍失败，请更新显卡驱动后重试。')
        try:
            from backend import torch_install as _torch
            self._task_detail('environment', 'CUDA 验证失败，正在重新安装 PyTorch')
            _torch.install(self.python, self.command, lambda m: self.log(str(m)),
                           extra_args=['--force-reinstall'],
                           should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set())
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise RuntimeError('任务已取消，可重试续传')
            self._task_detail('environment', '正在重新验证 CUDA 与建模组件')
            self.command(args, timeout=CUDA_VERIFY_TIMEOUT)
            self.log('PyTorch 已重装，CUDA 与建模组件验证通过。')
        except Exception as exc:
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise
            # 2026-12-08：报错要说人话、给下一步。原来只有"请检查 VC++ 运行库、
            # 驱动"，用户照着做也没用（真正原因往往是驱动版本低于轮子的 CUDA 版本）。
            _hint = _doc.cuda_mismatch_reason(info) or ''
            _extra = ('原因已定位：' + _hint) if _hint else (
                '如果反复失败，在 NVIDIA 官网把显卡驱动更新到最新后再试；'
                '驱动太旧时装再新版本的 PyTorch 也加载不了。')
            raise RuntimeError('PyTorch 加载失败，重装或完整 CUDA 验证仍未成功。'
                               + _extra
                               + f' 详情：{exc}') from exc

    def _pip_install_with_fallback(self, packages):
        """先镜像、再官方源；**每个源都重试 N 次**（runtime.install_retries）。"""
        from backend import install_retry as _retry
        attempts, backoff = _retry.retry_config(self.config)
        cmd = [self.python, '-m', 'pip', 'install', *packages]

        def _mirror():
            return self.command([*cmd, *PIP_ARGS])

        def _official():
            return self.command([*cmd, '--index-url', 'https://pypi.org/simple',
                                 '--timeout', '30', '--retries', '2'])

        _retry.try_sources(
            [('国内镜像', _mirror), ('PyPI 官方', _official)],
            what='依赖安装 ' + ','.join(packages[:3]),
            attempts=attempts, backoff=backoff, log=self.log,
            should_abort=lambda: self.cancelled.is_set() or self.install_abort.is_set(),
            sleep=time.sleep)

    def _find_ollama(self):
        candidates = [str(self.root / 'runtime' / 'ollama' / 'ollama.exe'), shutil.which('ollama')]
        local = os.environ.get('LOCALAPPDATA')
        if local:
            candidates.append(str(Path(local) / 'Programs/Ollama/ollama.exe'))
        if os.name == 'nt':
            try:
                import winreg
                keyname = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\{44E83376-CE68-45EB-8FC1-393500EB558C}_is1'
                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    for view in (0, winreg.KEY_WOW64_32KEY):
                        try:
                            with winreg.OpenKey(hive, keyname, 0, winreg.KEY_READ | view) as key:
                                location, _ = winreg.QueryValueEx(key, 'InstallLocation')
                            candidates.append(str(Path(os.path.expandvars(location)) / 'ollama.exe'))
                        except OSError:
                            continue
            except ImportError:
                pass
        return next((str(Path(p)) for p in candidates if p and Path(p).is_file()), '')

    def _wait_for_ollama_exe(self, attempts=10):
        for _ in range(attempts):
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise RuntimeError('任务已取消，可重试续传')
            exe = self._find_ollama()
            if exe:
                return exe
            if self.cancelled.wait(.5):
                raise RuntimeError('任务已取消，可重试续传')
        return ''

    def _run_ollama_installer(self, argv):
        # The installer may launch a long-lived tray app. Do not capture its
        # inherited stdout pipe; wait only for the actual installer process.
        with self.lock:
            if self.cancelled.is_set() or self.install_abort.is_set():
                raise RuntimeError('任务已取消，可重试续传')
            proc = subprocess.Popen(argv, cwd=self.root, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.children.add(proc)
        try:
            code = proc.wait()
        finally:
            with self.lock:
                self.children.discard(proc)
        if self.cancelled.is_set() or self.install_abort.is_set():
            raise RuntimeError('任务已取消，可重试续传')
        if code:
            raise RuntimeError(f'Ollama 安装失败（退出码 {code}），请重试')

    def _ensure_ollama(self):
        exe = self._find_ollama()
        if not exe:
            raise RuntimeError('Ollama 安装未完成')
        def ready():
            try:
                with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=2) as response:
                    payload = json.loads(response.read(2_000_000))
                return isinstance(payload, dict) and isinstance(payload.get('models'), list)
            except (OSError, ValueError, TypeError):
                return False
        if ready():
            return exe
        from backend.ollama_storage import service_environment
        env = service_environment(self.root, self.model_root, log=self.log)
        log_path = self.root / 'logs' / 'ollama-server.log'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Keep the server independent of the install task: pausing a pull
            # must not terminate a shared service or discard its partial layers.
            with log_path.open('ab') as log_file:
                proc = subprocess.Popen([exe, 'serve'], env=env, stdout=log_file,
                    stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as exc:
            raise RuntimeError(f'Ollama 后台程序无法启动：{exc}；请检查运行时和安全软件') from exc
        self.log('正在启动 Ollama 本地服务，首次启动可能需要较长时间。')
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.cancelled.wait(.5) or self.install_abort.is_set():
                raise RuntimeError('任务已取消')
            if ready():
                return exe
            if proc.poll() is not None:
                break
        if ready():
            return exe
        try:
            with log_path.open('rb') as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 3000))
                tail = f.read().decode('utf-8', errors='replace').strip()[-1200:]
        except OSError:
            tail = ''
        self.log('Ollama 服务日志：' + (tail or '无输出'))
        raise RuntimeError(f'Ollama 服务未能启动；请查看 {log_path}，并检查 11434 端口和显卡驱动')

    def _install_chat(self, items):
        frameworks = [item for item in items if item.kind != 'llm']
        models = [item for item in items if item.kind == 'llm']
        # 星枢：引擎由 _install_prerequisites 装；这里只下 GGUF，不碰 Ollama。
        if any(getattr(item, 'plugin_id', '') == 'xingshu' for item in models):
            self._task_detail('chat', '正在下载星枢 GGUF 模型（不安装 Ollama）')
            self.command([self.python, '-u', str(self.root / 'tools/fetch_xingshu.py'),
                          '--model-only', '--no-verify'])
            self._task_detail('chat', '星枢模型已就绪')
            return
        names = [item.repo for item in models]
        cache_key = hashlib.sha256(json.dumps(names, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]
        cache = Path(self.model_root) / '.forgeform-ollama-prefetch' / cache_key
        prefetch_cmd = [sys.executable, '-u', str(self.root / 'tools/prefetch_ollama.py'), '--cache', str(cache)]
        for name in names:
            prefetch_cmd.extend(['--model', name])
        def prepare_models():
            try:
                self._task_detail('chat', '正在与 Ollama 运行时并行下载对话模型文件')
                self.command(prefetch_cmd)
                return True
            except RuntimeError:
                if self.cancelled.is_set() or self.install_abort.is_set():
                    raise
                self.log('对话模型预下载失败，服务就绪后将使用 Ollama 自身下载。')
                return False
        # Prefetch only when the runtime has to be installed; avoid replacing
        # or redundantly downloading models from an existing Ollama service.
        try:
            has_pending = cache.is_dir() and any(cache.iterdir())
        except OSError:
            has_pending = False
        needs_runtime = bool(models and ((frameworks and not self._find_ollama()) or has_pending))
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(prepare_models) if needs_runtime else None
            try:
                self._install_prerequisites(frameworks)
                if not models:
                    return
                exe = self._ensure_ollama()
                if future and not future.done():
                    self._task_detail('chat', 'Ollama 服务已就绪，正在等待对话模型文件下载')
                prepared = future.result() if future else False
            except BaseException:
                if future:
                    self.install_abort.set()
                    self._stop_children()
                raise
        if prepared:
            try:
                self._task_detail('chat', '正在验证并登记已下载的对话模型')
                self.command([*prefetch_cmd, '--register'])
            except RuntimeError:
                if self.cancelled.is_set() or self.install_abort.is_set():
                    raise
                self.log('预下载文件登记失败，改用 Ollama 自身下载。')
        self.log('Ollama 按文件层下载并恢复模型，每层的进度可能从 0% 开始显示。')
        self._task_detail('chat', '正在由 Ollama 完成模型登记及验证')
        def pull(item):
            with self.lock:
                active = list(self.job.get('chat_downloads', []))
                self.job['chat_downloads'] = [*active, item.repo]
            try:
                self.command([exe, 'pull', item.repo])
            finally:
                with self.lock:
                    active = list(self.job.get('chat_downloads', []))
                    if item.repo in active:
                        active.remove(item.repo)
                    self.job['chat_downloads'] = active
        with ThreadPoolExecutor(max_workers=min(4, len(models))) as pool:
            futures = [pool.submit(pull, item) for item in models]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                with self.lock:
                    self.install_abort.set()
                self._stop_children()
                raise
        self._verify_ollama_models([item.repo for item in models])

    def _verify_ollama_models(self, expected):
        try:
            with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=5) as response:
                data = json.loads(response.read(2_000_000))
            if not isinstance(data.get('models'), list):
                raise ValueError('无模型列表')
            def normalized(name):
                name = str(name).lower()
                return name if ':' in name.rsplit('/', 1)[-1] else name + ':latest'
            found = {normalized(m.get('name') or m.get('model') or '')
                     for m in data['models'] if isinstance(m, dict)}
            missing = [name for name in expected if normalized(name) not in found]
            if missing:
                raise RuntimeError('Ollama 未确认所选模型已安装：' + '、'.join(missing))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise RuntimeError('无法验证 Ollama 模型，请检查服务并重试') from exc
        self.log('Ollama 服务与所选对话模型已验证。')

    def _download_models(self, model_items):
        if model_items:
            # 2026-12-18（邮箱 #167）：所有仓库统一 auto。之前 SD1.5 不在白名单被钉成
            # --mirror hf，本机连 huggingface.co 超时 → 全新安装整单失败；auto 会先走
            # hf-mirror 等可用源，有 ModelScope/Gitee 映射的仓库再按文件分流。
            manifest = []
            for item in model_items:
                mirror = "auto"
                manifest.append({'repo': item.repo, 'dest': item.dest, 'mirror': mirror,
                                 'include': list(item.include), 'exclude': list(item.exclude)})
            self.job.update(download_completed=0, download_total=0, download_active=[],
                            download_files=0, download_failed=0, download_preparing=len(manifest))
            self.log('与环境安装并行下载图片和建模模型。')
            temp_dir = self.root / 'temp'
            temp_dir.mkdir(parents=True, exist_ok=True)
            manifest_path = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.json',
                                                 prefix='ff-download-', dir=temp_dir, delete=False) as output:
                    manifest_path = Path(output.name)
                    json.dump(manifest, output, ensure_ascii=False)
                # 2026-12-18：HF 直连 16 线程 3.2MB/s、ModelScope 4 线程 2.8MB/s；
                # 每个仓库 2 个大文件交替走 HF/MS，两个仓库并发，凑满多主机带宽。
                workers = min(4, len(manifest))
                file_workers = 2
                try:
                    self.command([sys.executable, '-u', str(self.root / 'tools/fetch_bundle.py'),
                                  '--manifest', str(manifest_path), '--workers', str(workers),
                                  '--file-workers', str(file_workers), '--threads', '8'])
                except CommandFailed as exc:
                    lines = [line.strip() for line in exc.output_tail.splitlines() if line.strip()]
                    hint = next((line for line in reversed(lines)
                                 if any(key in line for key in ('列文件失败', '所有候选源', '无法列出',
                                                                'WinError', 'timeout', 'timed out', 'HTTP'))),
                                lines[-1] if lines else '')
                    detail = f'模型下载失败：{hint[:240]}' if hint else '模型下载失败，请查看详细记录后重试'
                    self._task_detail('models', detail)
                    self.log(detail)
                    raise RuntimeError(detail) from exc
            finally:
                if manifest_path is not None:
                    manifest_path.unlink(missing_ok=True)

    def quick_install(self, key, launch=False):
        if key not in self.plans:
            self.scan()
        if key == 'starter' and key not in self.plans and 'minimal' in self.plans:
            key = 'minimal'
        self.install(key)
        if launch and not self.cancelled.is_set():
            self.launch()

    @_exclusive_install
    def install(self, key, llm=""):
        # 调试/自检用：把"下载"跳过去，只走流程。默认关闭。
        # 加这个是因为"一键开始会不会真的开下载"只能这样验 —— 否则测一次要下 14 GB。
        if os.environ.get("FORGEFORM_INSTALL_DRYRUN") == "1":
            self.log(f"[dry-run] 跳过下载，方案 = {key}")
            self.job["step"] = self.job["total"]
            return
        if key not in self.plans:
            raise ValueError('请先重新扫描，再选择方案')
        plan = copy.deepcopy(self.plans[key])
        if not plan.fits:
            raise ValueError(plan.reason)
        # 星枢是方案自带的默认模型：resume 时 llm 会回传同一个 id，
        # 不能拿 Ollama 的 list_llm_choices 校验它（否则续装直接失败）。
        _xingshu_llm = next((d for d in plan.downloads
                             if d.kind == 'llm' and d.plugin_id == 'xingshu'), None)
        if llm and _xingshu_llm and llm == _xingshu_llm.repo:
            llm = ""
        if llm:
            from backend.backends.recommend import Download, list_llm_choices, _ollama_install_download
            if not self.snapshot:
                raise ValueError('请重新扫描硬件')
            hw = self.snapshot['hardware']
            choice = next((c for c in list_llm_choices(hw['vram_gb'], hw['ram_gb']) if c['model'] == llm), None)
            if not choice or not choice['fits']:
                raise ValueError('所选对话模型不适合当前硬件或不在支持清单中')
            plan.downloads = [d for d in plan.downloads if d.kind != 'llm']
            if not any(d.plugin_id == 'ollama' for d in plan.downloads):
                plan.downloads.insert(0, _ollama_install_download())
            plan.downloads.append(Download('llm', 'chat', llm, size_gb=choice['size_gb']))
            if hw['disk_free_gb'] < sum(d.size_gb for d in plan.downloads) * 1.2 + 5:
                raise ValueError('磁盘空间不足以安装所选对话模型与方案')
            plan.config_patch['agent'] = {'enabled': True, 'provider': 'ollama'}
            plan.config_patch.setdefault('models', {})['llm'] = {'default_model': llm,
                'fallback_model': llm, 'think': False, 'models': {llm: {'num_ctx': 2048 if hw['ram_gb'] < 20 else 4096}}}
        selected_llm = llm or next((d.repo for d in plan.downloads if d.kind == 'llm'), '')
        # ★ 2026-12-04 现场（6 GB 笔记本，plan=minimal）：
        #   方案里带了对话模型下载，但 config_patch 没写 `models.llm.default_model`，
        #   装完 config 里还是出厂默认 `qwen3.8:latest` —— 那台机器根本没这个模型，
        #   提示词扩写/非 Agent 路径一律 404。Agent 的 provider 也会残留成
        #   `strata`（示例配置里的 V100 专用值），在没有 8091 服务的机器上必失败。
        #   所以：只要这次装了对话模型，就把 provider/默认模型一起钉到这台机器上。
        if selected_llm:
            agent_patch = plan.config_patch.setdefault('agent', {})
            if any(d.plugin_id == 'xingshu' for d in plan.downloads if d.kind == 'llm'):
                agent_patch.update({'enabled': True, 'provider': 'openai',
                                    'openai_url': 'http://127.0.0.1:8090/v1',
                                    'openai_model': selected_llm})
            else:
                agent_patch.update({'enabled': True, 'provider': 'ollama'})
            llm_cfg = plan.config_patch.setdefault('models', {}).setdefault('llm', {})
            llm_cfg.setdefault('default_model', selected_llm)
            llm_cfg.setdefault('fallback_model', selected_llm)
            llm_cfg.setdefault('think', False)
            llm_cfg.setdefault('models', {}).setdefault(
                selected_llm, {'num_ctx': 2048 if (self.snapshot or {}).get('hardware', {}).get('ram_gb', 16) < 20 else 4096})
        self._write_install_session({'version': 1, 'key': key, 'llm': selected_llm,
                                     'model_root': self.model_root, 'state': 'running',
                                     'pid': os.getpid(), 'started_at': time.time()})
        serial_items = [d for d in plan.downloads if d.kind in ('framework', 'llm')]
        model_items = [d for d in plan.downloads if d.kind not in ('framework', 'llm')]
        chat_items = [d for d in serial_items if d.kind == 'llm' or d.plugin_id == 'ollama']
        env_items = [d for d in serial_items if d not in chat_items]
        need_runtime = not (self.root / '.venv' / '.deps-ok').exists()
        tasks = ([{'key': 'environment', 'label': '基础环境与推理组件', 'state': 'waiting'}]
                 if need_runtime or env_items else [])
        if chat_items:
            tasks.append({'key': 'chat', 'label': '对话环境与模型', 'state': 'waiting'})
        if model_items:
            tasks.append({'key': 'models', 'label': '图片与建模模型', 'state': 'waiting'})
        self.job['install_tasks'] = tasks
        self.job['total'] = len(tasks) + 1
        self.job.update(file='', percent=0.0, downloaded_mb=0.0, size_mb=0.0,
                        speed_mbps=0.0, eta_sec=0, label='正在并行准备所选内容')

        def task_state(key, state):
            with self.lock:
                self.job['install_tasks'] = [dict(t, state=state, detail='' if state == 'done' else t.get('detail', '')) if t['key'] == key else t
                                             for t in self.job['install_tasks']]
                self.job['step'] = sum(t['state'] == 'done' for t in self.job['install_tasks'])

        failures = []

        def run_task(key, fn):
            task_state(key, 'running')
            try:
                fn()
            except BaseException as exc:
                task_state(key, 'failed')
                with self.lock:
                    if not failures:
                        failures.append(exc)
                        self.install_abort.set()
                self._stop_children()
                raise
            task_state(key, 'done')

        # Ollama and model downloads do not need the inference venv. Keep pip
        # installs on one thread to avoid concurrent writes to that environment.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = []
            if model_items:
                futures.append(pool.submit(run_task, 'models', lambda: self._download_models(model_items)))
            if chat_items:
                futures.append(pool.submit(run_task, 'chat', lambda: self._install_chat(chat_items)))
            try:
                def prepare_environment():
                    if need_runtime:
                        self.runtime_install()
                    self._install_prerequisites(env_items)
                if need_runtime or env_items:
                    run_task('environment', prepare_environment)
                for future in futures:
                    future.result()
            except BaseException:
                # Prevent late child launches and terminate every owned process;
                # do not report a failed prerequisite as a user cancellation.
                with self.lock:
                    self.install_abort.set()
                self._stop_children()
                for future in futures:
                    try:
                        future.result()
                    except BaseException:
                        pass
                if failures:
                    raise failures[0]
                raise
            finally:
                self.install_abort.clear()
        # Test the actual downloaded weights in the environment that will load
        # them. An import or CUDA check alone cannot detect a DINO key mismatch.
        for item in plan.downloads:
            if item.kind == 'mesh' and item.plugin_id == 'hunyuan_mini':
                checkpoint = Path(item.dest) / 'hunyuan3d-dit-v2-mini' / 'model.fp16.safetensors'
                probe = (
                    'import json,struct,sys; from pathlib import Path; '
                    'from backend.runtime_compat import legacy_dinov2_mismatch; '
                    'p=Path(sys.argv[1]); '
                    'f=p.open("rb"); raw=f.read(8); '
                    'assert len(raw)==8, "3D 权重头不完整"; '
                    'n=struct.unpack("<Q",raw)[0]; '
                    'assert 2<=n<=64*1024*1024, "3D 权重头无效"; '
                    'header=json.loads(f.read(n)); f.close(); '
                    'assert isinstance(header,dict), "3D 权重头无效"; '
                    'reason=legacy_dinov2_mismatch(p); '
                    'assert not reason, reason; print("3D 权重与 DINOv2 命名检查通过")'
                )
                try:
                    self.command([self.python, '-c', probe, str(checkpoint)])
                except RuntimeError as exc:
                    raise RuntimeError('3D 权重或 DINOv2 运行环境兼容性检查失败，配置未保存；请查看详细记录') from exc
        # Commit only after every step succeeded. Failed downloads never become active.
        with self.lock:
            if self.cancelled.is_set():
                raise RuntimeError('任务已取消，配置未保存')
            save_config(self.root, plan.config_patch)
        self.job['step'] = self.job['total']
        self.log('模型及配置已保存。可以进入创作。')

        # ★ 2026-11-15：装完在本机跑一次实测，把真实吞吐写成样本。
        #   出厂包里不带任何耗时样本（outputs/ 不进发布包）—— 换台机器差几倍，
        #   拿别的机器的数字当基准只会让进度环乱跳。
        #   这里只测对话（约 2 秒）；出图/建模留给用户第一次真跑时自然累积。
        if not self.cancelled.is_set():
            try:
                self.log('本机实测校准（对话吞吐，约 2 秒）…')
                env = dict(os.environ)
                env['PYTHONPATH'] = str(self.root)
                proc = subprocess.run(
                    [self.python, '-u', str(self.root / 'tools/calibrate.py'), '--quick'],
                    cwd=str(self.root), env=env, capture_output=True, text=True, errors="replace",
                    timeout=180)
                tail = [ln for ln in (proc.stdout or '').splitlines() if 'tok/s' in ln]
                if tail:
                    self.log('校准完成：' + tail[-1].strip())
                else:
                    self.log('校准跳过（对话服务未就绪，首次生成时会自动累积）')
            except Exception as exc:
                self.log(f'校准跳过：{type(exc).__name__}')

    def catalog(self):
        from backend.plugins.spec import registry
        config = self.config()
        entries = []
        for p in registry(reload=True).all():
            kind = '3d' if p.kind == 'mesh' else p.kind
            cfg = config.get('models', {}).get(kind, {}).get(p.id, {})
            ref = cfg.get('path') or p.path
            entries.append({'id': p.id, 'kind': kind, 'label': p.label, 'repo': p.repo,
                'unavailable_reason': p.unavailable_reason, 'path': ref, 'installed': bool(ref and Path(ref).exists()), 'vram_hint': p.vram_hint})
        return entries

    @_exclusive_install
    def configure(self, data):
        # UI accepts only supported fields, never arbitrary config or shell commands.
        if self.job['status'] in ('running', 'cancelling', 'pausing'):
            raise ValueError('请等待当前安装完成后再保存')
        mode = data.get('mode', 'auto')
        quant = data.get('quant', 'auto')
        if mode not in ('auto', 'direct', 'comfyui') or quant not in ('auto', 'none', 'fp8', 'bnb8', 'bnb4', 'gguf'):
            raise ValueError('无效的后端或量化方式')
        patch = {'backend': {'mode': mode}, 'models': {}, 'stages': {}}
        from backend.plugins.spec import registry
        reg = registry(reload=True)
        for kind, plugkind in [('image', 'image'), ('3d', 'mesh')]:
            pid = data.get(kind, '')
            if not pid:
                continue
            plugin = reg.get(plugkind, pid)
            existing = self.config().get('models', {}).get(kind, {})
            if not plugin and pid not in existing:
                raise ValueError('未知模型：' + pid)
            if plugin and plugin.unavailable_reason:
                raise ValueError(plugin.unavailable_reason)
            path = data.get(kind + '_path', '').strip()
            if path and not Path(path).exists():
                raise ValueError('模型路径不存在：' + path)
            cfg = {'quant': quant if kind == 'image' else 'none'}
            if path:
                cfg['path'] = str(Path(path).resolve())
            if plugin:
                if plugin.pipeline: cfg['pipeline'] = plugin.pipeline
                if plugin.loader: cfg['loader'] = plugin.loader
            patch['models'][kind] = {pid: cfg}
            patch['stages'][kind] = {'default_model': pid}
        model = data.get('llm', '').strip()
        endpoint = data.get('endpoint', '').strip().rstrip('/')
        if model:
            from urllib.parse import urlsplit
            parsed = urlsplit(endpoint)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('请输入有效的兼容 API 地址')
            patch['agent'] = {'enabled': True, 'provider': 'strata', 'strata_url': endpoint, 'strata_model': model}
        save_config(self.root, patch)
        return {'ok': True, 'message': '配置已保存；新生成任务使用新模型，对话服务变更在重开创作后生效。'}

    def workspace_ready(self):
        if self.app and self.app.poll() is None:
            return True
        if not self.attached_workspace:
            # A non-desktop Studio (e.g. opened as a plain page) may still
            # share an already-running workspace of this installation. Check
            # only when something is actually listening, so an idle poll does
            # not pay a 0.65s HTTP timeout.
            from backend import ports as _ports
            if not _ports.who_is(self.app_port).get('busy'):
                return False
        # A borrowed workspace never becomes an owned child. Verify it on each
        # refresh in case a different application has taken over the port.
        from backend.ports import norm_root
        try:
            url = f'http://127.0.0.1:{self.app_port}/__forgeform_id'
            with urllib.request.urlopen(url, timeout=.65) as response:
                identity = json.load(response)
            ui = identity.get('workspace_ui')
            # Missing tag = workspace from an older 5.x build of this same
            # installation; attach instead of spawning a duplicate app.
            return (identity.get('kind') == 'app' and ui in (None, '', 'forge-local-1') and
                    norm_root(identity.get('root')) == norm_root(str(self.root)))
        except (OSError, ValueError, AttributeError, TypeError):
            return False

    def launch(self):
        if self.workspace_ready():
            return
        with self._launch_lock:
            if self.workspace_ready():
                return
            try:
                with _installation_lock(self.root):
                    if self.workspace_ready():
                        return
                    self._launch_now()
            except RuntimeError as exc:
                # Another Studio/installer process owns the install lock.
                # Wait for its workspace identity instead of spawning a twin.
                if '另一窗口' in str(exc):
                    for _ in range(30):
                        if self.workspace_ready():
                            return
                        time.sleep(.5)
                raise

    def _launch_now(self):
        if not (self.root / '.venv' / '.deps-ok').exists():
            raise RuntimeError('请先在环境页面安装基础环境')
        if not (self.root / 'config.json').exists():
            raise RuntimeError('请先选择方案完成配置')
        # Another window may be using an existing app, even from this install.
        # A matching process is not evidence that it is stale: never kill it.
        from backend import ports as _ports
        logs = self.root / 'logs'
        logs.mkdir(exist_ok=True)
        for attempt in range(3):
            _who = _ports.who_is(self.app_port)
            if _who['busy']:
                _alt = _ports.pick_free(self.app_port + 1, 20, avoid=(7861, 7863))
                if not _alt:
                    raise RuntimeError(f'端口 {self.app_port} 起 20 个都被占用，无法启动')
                self.log(f'{self.app_port} 被占用（{_who["hint"]}），创作空间改用 {_alt}')
                self.app_port = _alt
            env = dict(os.environ, PYTHONPATH='', PYTHONUTF8='1', GRADIO_ANALYTICS_ENABLED='False', FOUNDRY_PORT=str(self.app_port),
                       FOUNDRY_HOST='127.0.0.1', FOUNDRY_PORT_STRICT='1')
            with (logs / 'studio-app.log').open('a', encoding='utf-8') as output:
                self.app = subprocess.Popen([self.python, str(self.root / 'app.py')], cwd=self.root,
                    env=env, stdout=output, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            for _ in range(120):
                if self.app.poll() is not None:
                    # Another process may take the chosen port between the
                    # preflight and the child binding it. Retry only then.
                    if attempt < 2 and _ports.who_is(self.app_port)['busy']:
                        self.app = None
                        break
                    tail = (logs / 'studio-app.log').read_text(encoding='utf-8', errors='replace')[-5000:]
                    self.log(tail)
                    raise RuntimeError('创作服务启动失败，请展开详细记录')
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{self.app_port}/__forgeform_id', timeout=1) as response:
                        ident = json.loads(response.read(8192))
                    if (ident.get('kind') == 'app' and
                            _ports.norm_root(ident.get('root')) == _ports.norm_root(str(self.root))):
                        self.log('创作服务已就绪')
                        return
                except (OSError, ValueError, AttributeError, TypeError):
                    pass
                time.sleep(.5)
            else:
                break
        # Only stop the process started by this Studio instance.
        if self.app and self.app.poll() is None:
            self.app.terminate()
        self.app = None
        raise RuntimeError('创作服务启动超时，请查看 logs/studio-app.log')

    # ══════════════════════════════════════════════════════════
    # 删除：单个模型 / 整个铸想
    # ══════════════════════════════════════════════════════════
    #
    # 安全边界（很重要）：
    #   · 只删**铸想自己下的**东西。ComfyUI 的 models 目录是用户的其他资产，
    #     哪怕铸想读它、也不能删它 —— 一旦删了，用户别的工具全废。
    #   · 删除前先算清楚"要删什么、多大"，让界面能列清单给用户确认。
    #   · 不接受前端传路径，只接受 catalog 里的 id / 固定的 scope 名。

    def _deletable_roots(self):
        """铸想自己拥有的、可以安全删除的目录。"""
        m = self.root / 'models'
        return [m] if m.exists() and self._safe_local(m) else []

    def _safe_local(self, path):
        """Only physical children of this installation; never follow reparse points."""
        try:
            relative = path.absolute().relative_to(self.root.absolute())
            if not relative.parts:
                return False
            current = self.root
            for part in relative.parts:
                current = current / part
                if current.is_symlink() or getattr(current.lstat(), 'st_file_attributes', 0) & 0x400:
                    return False
            path.resolve().relative_to(self.root.resolve())
            return True
        except (OSError, ValueError):
            return False

    def _check_delete(self, path):
        if not self._safe_local(path):
            raise ValueError('拒绝删除外部目录或链接：' + str(path))
        if path.is_dir():
            for child in path.rglob('*'):
                if not self._safe_local(child):
                    raise ValueError('目录包含链接，需手动检查：' + str(child))

    def _check_app_stopped(self):
        if self.app and self.app.poll() is None:
            raise ValueError('请先关闭创作进程，再删除数据')

    def _under_deletable(self, path: Path) -> bool:
        """这个路径是否落在铸想可删范围内（resolve 后比较，防 ../ 与符号链接）。"""
        try:
            real = path.resolve()
        except Exception:
            return False
        for root in self._deletable_roots():
            try:
                relative = real.relative_to(root.resolve())
                return bool(relative.parts) and self._safe_local(path)
            except ValueError:
                continue
        return False

    def model_removable(self, model_id: str) -> tuple[bool, str]:
        from backend.plugins.spec import registry
        cfg = self.config()
        for p in registry(reload=True).all():
            kind = '3d' if p.kind == 'mesh' else p.kind
            if p.id != model_id:
                continue
            node = (cfg.get('models') or {}).get(kind, {}).get(p.id, {})
            ref = node.get('path') or p.path
            if not ref:
                return False, '这个模型没有记录本地路径'
            path = Path(os.path.expandvars(str(ref)))
            if not path.exists():
                return False, '文件不存在（可能已经删过）'
            if path.is_file() and not self._under_deletable(path):
                return False, '不在铸想可管理的目录内（可能是 ComfyUI 的共享权重，不做删除）'
            if path.is_dir() and not self._under_deletable(path):
                return False, '不在铸想可管理的目录内（可能是 ComfyUI 的共享权重，不做删除）'
            return True, ''
        return False, '没有这个模型'

    @_exclusive_install
    def remove_model(self, model_id: str):
        with self.lock:
            return self._remove_model(model_id)

    def _remove_model(self, model_id: str):
        if self.job['status'] == 'running':
            raise ValueError('请等待当前任务完成后再删除模型')
        self._check_app_stopped()
        ok, why = self.model_removable(model_id)
        if not ok:
            raise ValueError(why)
        from backend.plugins.spec import registry
        cfg = self.config()
        for p in registry(reload=True).all():
            kind = '3d' if p.kind == 'mesh' else p.kind
            if p.id != model_id:
                continue
            node = (cfg.get('models') or {}).get(kind, {}).get(p.id, {})
            ref = node.get('path') or p.path
            path = Path(os.path.expandvars(str(ref)))
            self._check_delete(path)
            freed = self._dir_size(path)
            self.log(f'删除模型 {model_id}: {path}')
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            self.log(f'已删除，释放 {freed / 1024 ** 3:.2f} GB')
            return {'ok': True, 'freed_gb': round(freed / 1024 ** 3, 2)}
        raise ValueError('没有这个模型')

    @staticmethod
    def _dir_size(path: Path) -> int:
        try:
            if path.is_file():
                return path.stat().st_size
            total = 0
            for f in path.rglob('*'):
                if f.is_file():
                    total += f.stat().st_size
            return total
        except Exception:
            return 0

    def purge_plan(self):
        """列出"彻底删除铸想"会删掉什么、各多大。界面拿它做确认清单。"""
        items = []
        venv = self.root / '.venv'
        if venv.exists():
            items.append({'key': 'venv', 'label': 'Python 运行环境（.venv）',
                          'path': str(venv), 'size_gb': round(self._dir_size(venv) / 1024 ** 3, 2),
                          'note': '删除后需要重新安装依赖才能再用'})
        for r in self._deletable_roots():
            items.append({'key': 'models', 'label': '模型权重',
                          'path': str(r), 'size_gb': round(self._dir_size(r) / 1024 ** 3, 2),
                          'note': 'ComfyUI 的共享权重不在此列'})
        for key, label, note in (
            ('outputs', '生成结果与模型库', '含已生成的图片/GLB/STL，删了不可恢复'),
            ('logs', '日志', '排查问题用'),
            ('temp', '临时文件', ''),
            ('projects', '对话组存档', '每个对话组的 project.json 与候选图'),
            # ★ 2026-12-08 补：下面这几项以前**清单里没有、删除时也漏了**，
        #   于是"一键卸载"之后它们都留在原地（实测用户反馈"还有残留"）。
            ('.desktop-venv', '桌面窗口运行环境', 'pywebview 那套依赖'),
            ('runtime', '运行时数据', 'port/state/agent token 等'),
        ):
            d = self.root / key
            if d.exists():
                items.append({'key': key, 'label': label, 'path': str(d),
                              'size_gb': round(self._dir_size(d) / 1024 ** 3, 2),
                              'note': note})
        # config.json 及其所有备份（config.json.bak / .bak_xxx / .bak-strata …）
        for cfg_path in self._config_files():
            items.append({'key': 'config', 'label': cfg_path.name, 'path': str(cfg_path),
                          'size_gb': 0.0, 'note': '删了下次启动会重新生成'})
        # .secrets / .env：API key 等（里面有用户的凭据，卸载必须带走）
        for name in ('.secrets', '.env'):
            p_ = self.root / name
            if p_.exists():
                items.append({'key': 'secrets', 'label': name,
                              'path': str(p_), 'size_gb': 0.0,
                              'note': '含 API 密钥等凭据'})
        # 后台分离任务的残留（forgeform-uninstall-*.py / .ff-* 临时文件）
        for p_ in self._temp_leftovers():
            items.append({'key': 'temp_leftover', 'label': p_.name,
                          'path': str(p_), 'size_gb': 0.0, 'note': '卸载/更新时的临时脚本'})
        return {'items': items,
                'total_gb': round(sum(i['size_gb'] for i in items), 2)}

    def _config_files(self):
        """config.json 与它的所有备份（bak / bak_xxx / bak-strata …）。"""
        out = []
        try:
            for p_ in sorted(self.root.glob('config.json*')):
                if p_.is_file():
                    out.append(p_)
        except OSError:
            pass
        return out

    def _temp_leftovers(self):
        """%TEMP% 里铸想自己留下的东西。

        收尾脚本 `forgeform-uninstall-<pid>.py` 是**退出前才写的**，
        正常流程下会被删；但卸载中途失败或机器重启时会残留。
        再带上以前版本可能留下的 `ff-*` 临时目录。只在名字明确属于铸想时才删。
        """
        out = []
        try:
            tmp = Path(tempfile.gettempdir())
            for pat in ('forgeform-uninstall-*.py', 'forgeform-*.tmp'):
                out.extend(p_ for p_ in tmp.glob(pat) if p_.is_file())
        except OSError:
            pass
        return out

    def uninstall_plan(self):
        """一键卸载前的清单：会删什么、多大。只列铸想自己装的东西。

        ★ 2026-12-08：去重。原来 `models`（固定 key）和 `models_dir`
          （_deletable_roots 的结果）指向**同一个目录**，清单里出现两次，
          合计大小也跟着虚高（实测 12.99 GB 被算了两次）。
          这里统一按真实路径去重，清单和总量都对得上实际会删的东西。
        """
        items = []
        seen_paths = set()

        def add(key, path, note='', gb=None):
            try:
                real = str(Path(path).resolve())
            except OSError:
                real = str(path)
            if real in seen_paths:
                return
            seen_paths.add(real)
            items.append({'key': key, 'path': str(path),
                          'gb': (round(self._dir_size(Path(path)) / 1024 ** 3, 2)
                                 if gb is None else gb),
                          'note': note})

        for key in ('runtime', '.desktop-venv', 'venv', 'models',
                    'outputs', 'logs', 'temp', 'projects'):
            d = self.root / ('.venv' if key == 'venv' else key)
            if d.exists():
                add(key, d)
        for r in self._deletable_roots():
            if r.exists():
                add('models_dir', r)
        extras = []
        # Ollama：只列铸想自己拉的模型（记录在 models/.ollama-pulled.json）
        reg = self.root / 'models' / '.ollama-pulled.json'
        if reg.is_file():
            try:
                names = json.loads(reg.read_text(encoding='utf-8'))
                if names:
                    extras.append({'key': 'ollama_models', 'count': len(names),
                                   'names': list(names)[:20],
                                   'note': '铸想拉过的 Ollama 模型'})
            except (OSError, ValueError):
                pass
        # ComfyUI：只列铸想自己建的目录（root\comfyui），不碰用户指定的外部目录
        comfy = self.root / 'comfyui'
        if comfy.exists():
            add('comfyui', comfy)
        # 快捷方式（桌面 + 开始菜单）与安装目录本身
        shortcuts = self._shortcut_paths()
        for sp in shortcuts:
            if Path(sp).exists():
                add('shortcut', sp, note='铸想快捷方式', gb=0.0)
        # %LOCALAPPDATA%\ForgeForm（铸想自建的运行时目录）
        local_rt = Path(os.environ.get('LOCALAPPDATA', '')) / 'ForgeForm'
        if local_rt.is_dir() and os.environ.get('LOCALAPPDATA'):
            add('local_runtime', local_rt)
        # ★ 2026-12-08：以前这几项**清单里没有、删除时也漏了**，
        #   于是"一键卸载"之后它们都留在原地（用户反馈"还有残留"）。
        #   注意 add() 会按真实路径去重，重复写不会导致清单重复。
        for cfg_path in self._config_files():
            add('config', cfg_path, note='配置（含备份会一起删）', gb=0.0)
        for name in ('.secrets', '.env'):
            p_ = self.root / name
            if p_.exists():
                add('secrets', p_, note='含 API 密钥等凭据', gb=0.0)
        for p_ in self._temp_leftovers():
            add('temp_leftover', p_, note='卸载/更新时的临时脚本', gb=0.0)
        items.append({'key': 'install_dir', 'path': str(self.root),
                      'gb': round(self._dir_size(self.root) / 1024 ** 3, 2),
                      'note': '安装目录本身（最后删）'})
        return {'ok': True, 'items': items, 'extras': extras,
                'root': str(self.root)}

    def _shortcut_paths(self):
        """铸想自己建的快捷方式。

        ★★ 2026-12-08 重写（第一版会误删别人的图标）★★

        第一版只按**名字**匹配，实测在开发机上把这三枚也列进了删除清单：
            ZYKT Agent Pro.lnk   → C:\\...\\Programs\\ZYKT v2\\zykt-desktop.exe
            ZYKT Local Server.lnk → msedge.exe
            ZYKT Server.lnk       → msedge.exe
        它们**都不是铸想**（ZYKT 是另一套产品）。只凭"名字里带 ZYKT"就删，
        等于卸载铸想时顺手删掉别人的快捷方式。

        现在只认两种证据：
          ① 名字精确是铸想的两个已知名，且**目标/工作目录指向本安装目录**；
          ② 名字里带铸想标识，且**目标指向本安装目录**（防止装到别的盘时漏删）。
        指向别处的同名图标一律不动。
        """
        out = []
        try:
            root = Path(self.root).resolve()
            dirs = [os.path.join(os.path.expanduser('~'), 'Desktop'),
                    os.path.join(os.path.expanduser('~'), 'OneDrive', 'Desktop'),
                    os.path.join(os.environ.get('APPDATA', ''), 'Microsoft', 'Windows',
                                 'Start Menu', 'Programs')]
        except Exception:
            return out

        def target_of(lnk: Path) -> str:
            """快捷方式的目标 + 工作目录（取不到返回空串）。"""
            try:
                import win32com.client                      # 装了 pywin32 时最准
                sh = win32com.client.Dispatch('WScript.Shell')
                sc = sh.CreateShortcut(str(lnk))
                return f'{sc.TargetPath}|{sc.WorkingDirectory}'
            except Exception:
                pass
            try:
                # 没有 pywin32：.lnk 里的路径可能是 ANSI，也可能是 UTF-16LE；
                # 只按 mbcs 解会漏掉中文/非 ASCII 路径，卸载就留下开始菜单图标。
                raw = lnk.read_bytes()
                return (raw.decode('utf-16le', 'ignore') + '|' +
                        raw.decode('mbcs', 'ignore'))
            except OSError:
                return ''

        for d in dirs:
            if not d or not os.path.isdir(d):
                continue
            for p_ in Path(d).glob('*.lnk'):
                name = p_.name
                if not ('铸想' in name or 'forgeform' in name.lower()):
                    continue
                blob = target_of(p_)
                if not blob:
                    continue
                # 只认指向本安装目录的（大小写不敏感、兼容正反斜杠）
                norm = blob.replace('/', '\\').lower()
                if str(root).lower() not in norm and str(root).lower().replace('\\', '/') not in blob.lower():
                    continue
                out.append(str(p_))
        return out

    @staticmethod
    def _registry_uninstall_keys():
        """注册表里「应用和功能」中的铸想条目（Inno Setup 的 *_is1 键等）。

        2026-12-08 补：原来完全没碰注册表，卸载后「设置 → 应用」里仍留一条
        点不动的铸想 —— 这是"没卸载干净"最常见的观感来源。
        """
        names = ('ForgeForm', '铸想', 'ZYKT')
        subs = (r'Software\Microsoft\Windows\CurrentVersion\Uninstall',
                r'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall')

        def scan(hive):
            found = []
            for sub in subs:
                try:
                    import winreg
                    with winreg.OpenKey(hive, sub) as root_key:
                        for i in range(winreg.QueryInfoKey(root_key)[0]):
                            try:
                                name = winreg.EnumKey(root_key, i)
                                with winreg.OpenKey(root_key, name) as k:
                                    try:
                                        display, _ = winreg.QueryValueEx(k, 'DisplayName')
                                    except OSError:
                                        display = name
                                if any(t.lower() in str(display).lower() for t in names) \
                                        or any(t.lower() in str(name).lower() for t in names):
                                    found.append((hive, sub, name, str(display)))
                            except OSError:
                                continue
                except OSError:
                    continue
            return found

        out = []
        if os.name != 'nt':
            return out
        try:
            import winreg
            out.extend(scan(winreg.HKEY_CURRENT_USER))
            out.extend(scan(winreg.HKEY_LOCAL_MACHINE))
        except Exception:
            pass
        return out

    @_exclusive_install
    def uninstall_full(self, data=None):
        """一键卸载：先停创作空间 → 删 venv/模型/产物/配置 → 删铸想拉的 Ollama 模型 → 最后删安装目录本身。

        不碰：用户指定的外部 ComfyUI 目录、非铸想拉的 Ollama 模型。
        """
        data = data or {}
        stop_ollama = bool(data.get('remove_ollama_models'))
        self._stop_app_for_update()
        # ★★ 2026-12-08：收尾脚本必须在**删任何东西之前**复制到安装目录之外。★★
        #   原来先 rmtree 再复制 backend/uninstall_finisher.py —— 那时脚本已经没了，
        #   收尾进程根本起不来，被占用的 .venv / 日志 / runtime/installation-lock.log
        #   就永久留在这台机器上（用户看到"卸载完成，文件还在"）。
        runner = None
        try:
            import tempfile
            _fin = self.root / 'backend' / 'uninstall_finisher.py'
            if _fin.is_file():
                runner = Path(tempfile.gettempdir()) / f'forgeform-uninstall-{os.getpid()}.py'
                shutil.copyfile(str(_fin), str(runner))
        except OSError as exc:
            self.log('卸载收尾脚本复制失败：' + str(exc))
        report = []
        try:
            res = self.purge('all')
            report.append(('forgeform_data', res.get('freed_gb', 0)))
        except PermissionError as exc:
            # 文件被占用（日志、venv 里的 python）—— 记下来继续删其他的，最后由延迟进程收尾
            self.log('部分文件正在被使用，将在退出后删除：' + str(exc))
        except Exception as exc:                       # noqa: BLE001
            self.log('删铸想数据时出错：' + str(exc))
        if stop_ollama:
            reg = self.root / 'models' / '.ollama-pulled.json'
            names = []
            if reg.is_file():
                try:
                    names = list(json.loads(reg.read_text(encoding='utf-8')))
                except (OSError, ValueError):
                    names = []
            for name in names:
                try:
                    self.command(['ollama', 'rm', name])
                    report.append(('ollama:' + name, 0))
                except Exception as exc:               # noqa: BLE001
                    self.log(f'删 Ollama 模型 {name} 失败：{exc}')
        # ComfyUI：只删 root\comfyui（铸想自建的）
        comfy = self.root / 'comfyui'
        if comfy.exists() and self._safe_local(comfy):
            freed = self._dir_size(comfy)
            shutil.rmtree(comfy, ignore_errors=True)
            report.append(('comfyui', round(freed / 1024 ** 3, 2)))
        # 快捷方式
        for sp in self._shortcut_paths():
            try:
                os.remove(sp)
                report.append(('shortcut:' + os.path.basename(sp), 0))
            except OSError as exc:
                self.log('删快捷方式失败：' + str(exc))
        # %LOCALAPPDATA%\ForgeForm
        local_rt = Path(os.environ.get('LOCALAPPDATA', '')) / 'ForgeForm'
        if local_rt.is_dir() and os.environ.get('LOCALAPPDATA'):
            freed = self._dir_size(local_rt)
            shutil.rmtree(local_rt, ignore_errors=True)
            if local_rt.exists():
                self.log('部分文件占用中，重启后再删一次即可：' + str(local_rt))
            else:
                report.append(('local_runtime', round(freed / 1024 ** 3, 2)))
        # ★ 2026-12-08：注册表「应用和功能」条目（HKCU 能删，HKLM 需要管理员）
        for hive, sub, name, display in self._registry_uninstall_keys():
            try:
                import winreg
                winreg.DeleteKey(hive, sub + '\\' + name)
                report.append(('registry:' + display, 0))
            except PermissionError:
                self.log(f'注册表条目 {display} 需要管理员权限才能删；'
                         f'请以管理员身份重跑一次，或到「设置 → 应用」里手动移除。')
            except OSError as exc:
                self.log(f'删注册表条目 {display} 失败：{exc}')
        # ★ 2026-12-08：要把 Ollama 服务一起停掉 —— 只删模型不停服务的话，
        #   用户机器上会留一个占着 11434 而且没有模型的 Ollama 后台进程。
        if data.get('remove_ollama_service'):
            try:
                self.command(['ollama', 'serve', 'stop'])
                report.append(('ollama_service_stopped', 0))
            except Exception as exc:                   # noqa: BLE001
                self.log(f'停止 Ollama 服务失败（可能本来就没在跑）：{exc}')
        root_path = Path(str(self.root)).resolve()
        self.log(f'卸载完成：{report}')
        # 最后删安装目录本身（当前进程在该目录内，先尝试删，剩下的交给一个延迟任务）
        try:
            shutil.rmtree(root_path, ignore_errors=True)
        except OSError as exc:
            self.log('删安装目录时有文件被占用：' + str(exc))
        # 交给独立的收尾进程：等我们退出后，再把安装目录彻底删掉。
        # （脚本已在函数开头复制到 %TEMP%；这里只负责启动。）
        if runner and runner.is_file():
            try:
                flags = 0
                if os.name == 'nt':
                    flags = (getattr(subprocess, 'DETACHED_PROCESS', 0)
                             | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
                subprocess.Popen([sys.executable, str(runner), str(root_path), str(os.getpid())],
                                 close_fds=True, creationflags=flags,
                                 # ★ cwd 必须在安装目录之外：收尾进程若以"正在被删的目录"
                                 #   为当前目录，Windows 不允许删除它，目录只会剩个空壳。
                                 cwd=str(Path(tempfile.gettempdir())),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.log('卸载收尾已安排：将先结束所有铸想进程，再删 ' + str(root_path))
            except OSError as exc:
                self.log('卸载收尾进程启动失败：' + str(exc))
        # ★★ 2026-12-08：卸载要能**自证干净**。★★
        #   原来无论如何都回一句"已完全卸载"，但实测有残留（.desktop-venv、
        #   config.json.bak*、.secrets、注册表条目，以及被占用的 install_dir）。
        #   现在逐项复查，把真正没删掉的列出来，并且**不再谎报成功**。
        leftovers = self._uninstall_leftovers(root_path)
        # 安装目录本身此刻必然还在（进程就在里面跑），由刚排好的收尾任务删，
        # 不算"没卸载干净"，否则每次成功的卸载都会报一条假残留。
        if leftovers and runner and runner.is_file() and leftovers == [str(root_path)]:
            leftovers = []
        if leftovers:
            self.log('以下内容仍存在（可能被占用或需要管理员权限）：'
                     + '；'.join(leftovers[:12]))
        # 卸载完成后 Studio 自己也该退出（原来这段代码在 return 之后，从不执行）
        self._die_soon()
        return {'ok': not leftovers, 'report': report, 'leftovers': leftovers,
                'message': ('铸想已完全卸载（含安装目录与快捷方式）。' if not leftovers
                            else f'卸载已执行，但有 {len(leftovers)} 项未能删除。'
                                 '它们会在本进程退出后由收尾任务再删一次；'
                                 '若重启后仍在，请以管理员身份重跑卸载。')}

    def _uninstall_leftovers(self, root_path: Path) -> list:
        """卸载后复查：声明要删的东西还在不在。"""
        left = []
        checks = [root_path, root_path / '.venv', root_path / '.desktop-venv',
                  root_path / 'models', root_path / 'outputs', root_path / 'projects',
                  root_path / '.secrets']
        try:
            checks.extend(self._config_files())
            checks.extend(Path(p) for p in self._shortcut_paths())
            lr = Path(os.environ.get('LOCALAPPDATA', '')) / 'ForgeForm'
            if os.environ.get('LOCALAPPDATA'):
                checks.append(lr)
        except Exception:
            pass
        for p_ in checks:
            try:
                if p_ and p_.exists():
                    left.append(str(p_))
            except OSError:
                continue
        for hive, sub, name, display in self._registry_uninstall_keys():
            left.append('registry:' + display)
        return left

    def _die_soon(self, delay: float = 1.5):
        """卸载/更新后让本进程自己退出。

        ★ 2026-12-08：这段原来写在 `return` **之后**（永远执行不到），
          所以卸载完 Studio 其实还活着 —— 用户看到"卸载完成"但窗口还在。
          现在抽成方法，由调用方在返回前显式触发。
        """
        def _die():
            import time as _t
            try:
                self.extreme.restore()
            except (OSError, RuntimeError) as exc:
                self._extreme_recovery_failed(exc)
                try:
                    if os.name == 'nt':
                        import ctypes
                        ctypes.windll.user32.MessageBoxW(
                            0,
                            '极致模式未能完全恢复：' + str(exc)[:200] +
                            '\n请重开铸想后退出极致模式，或重启 Windows。',
                            '铸想 ForgeForm', 0x10)
                except (AttributeError, OSError):
                    pass
            _t.sleep(delay)
            os._exit(0)
        import threading as _th
        _th.Thread(target=_die, daemon=True).start()

    def purge(self, scope: str = 'all'):
        """删掉铸想自己装的东西。scope: all | runtime | models | outputs。

        **不删**：ComfyUI 目录、用户指定的外部模型目录、仓库源码本身。
        """
        self._check_app_stopped()
        scope = (scope or 'all').lower()
        if scope not in ('all', 'runtime', 'models', 'outputs'):
            raise ValueError('未知清理范围')
        selected = {'all': None, 'runtime': {'venv'}, 'models': {'models'}, 'outputs': {'outputs', 'logs', 'temp', 'projects'}}[scope]
        for item in self.purge_plan()['items']:
            # ★ 2026-12-08：%TEMP% 里的收尾脚本不能过 _check_delete —— 它在安装目录之外，
            #   `_check_delete` 会抛「拒绝删除外部目录」，而这一句在**删任何东西之前**，
            #   于是整个 purge 一行没删就失败：用户看到"卸载完成"，.venv / models 全在。
            #   这些名字已在 `_temp_leftovers()` 里按白名单匹配过，跳过校验是安全的。
            if item['key'] == 'temp_leftover':
                continue
            if selected is None or item['key'] in selected:
                self._check_delete(Path(item['path']))
        removed = []
        if scope in ('all', 'runtime'):
            for key in ('.venv', '.desktop-venv', 'runtime'):
                venv = self.root / key
                if venv.exists():
                    freed = self._dir_size(venv)
                    shutil.rmtree(venv)
                    removed.append((key, round(freed / 1024 ** 3, 2)))
        if scope in ('all', 'models'):
            for r in self._deletable_roots():
                if r.exists():
                    freed = self._dir_size(r)
                    shutil.rmtree(r)
                    removed.append((str(r), round(freed / 1024 ** 3, 2)))
        if scope in ('all', 'outputs'):
            for key in ('outputs', 'logs', 'temp', 'projects'):
                d = self.root / key
                if d.exists():
                    freed = self._dir_size(d)
                    shutil.rmtree(d)
                    removed.append((key, round(freed / 1024 ** 3, 2)))
        if scope == 'all':
            # ★ 2026-12-08：配置的所有备份、凭据、临时残留都要一起走。
            #   原来只删 config.json 一个文件，`config.json.bak*` 全留在目录里；
            #   `.secrets/.env` 里是 API 密钥 —— 卸载后还能被读出来是安全隐患。
            for cfg_path in self._config_files():
                try:
                    cfg_path.unlink(missing_ok=True)
                    removed.append((cfg_path.name, 0.0))
                except OSError as exc:
                    self.log(f'删 {cfg_path.name} 失败：{exc}')
            for name in ('.secrets', '.env'):
                p_ = self.root / name
                try:
                    if p_.is_dir():
                        shutil.rmtree(p_, ignore_errors=True)
                    else:
                        p_.unlink(missing_ok=True)
                    if not p_.exists():
                        removed.append((name, 0.0))
                except OSError as exc:
                    self.log(f'删 {name} 失败：{exc}')
            for p_ in self._temp_leftovers():
                try:
                    p_.unlink(missing_ok=True)
                    removed.append((f'temp:{p_.name}', 0.0))
                except OSError:
                    pass
        total = round(sum(g for _, g in removed), 2)
        self.log(f'已删除：{removed}，共释放 {total} GB')
        return {'ok': True, 'removed': removed, 'freed_gb': total}

    def hardware(self):
        """实时硬件快照。给界面的监控面板用，每 2 秒拉一次。

        数据来自 backend/monitor.py 的 HardwareMonitor（同一个实例维护历史曲线），
        所以连续调用会拿到滚动的 cpu_hist / vram_hist 等序列，前端直接画折线。
        采集失败时返回 ok=False + 原因，不让监控把界面拖死。
        """
        try:
            from .monitor import get_stats
            snap = get_stats()
            return {'ok': True, 'ts': time.time(), **snap}
        except Exception as exc:
            return {'ok': False, 'ts': time.time(),
                    'error': f'{type(exc).__name__}: {exc}'}

    def status(self):
        ready = self.workspace_ready()
        with self.lock:
            return {'job': copy.deepcopy(self.job), 'snapshot': self.snapshot,
                'extreme_active': self.extreme.result is not None,
                'install_session': self._read_install_session(),
                'ready': ready,
                'app_url': f'http://127.0.0.1:{self.app_port}',
                'runtime_ready': (self.root / '.venv' / '.deps-ok').exists()}


def make_server(studio, port=7861):
    from backend.gs_jobs import GaussianJobs
    gaussian = GaussianJobs(studio.root)

    class Handler(BaseHTTPRequestHandler):
        def send(self, data, status=200, mime='application/json'):
            body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', mime if mime in ('application/wasm','application/octet-stream') else mime + '; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            # ★ 2026-11-17 身份头：这台机器上可能并存两份铸想（旧版 D:\AI-Workshop
            #   和现在这份）。带根目录才能区分"自己人"和"另一份安装"，
            #   否则新装的会被判成"已经在跑"直接退出。
            try:
                from backend.ports import ROOT_HEADER, ROOT_TAG
                self.send_header(ROOT_HEADER, ROOT_TAG)
            except Exception:
                pass
            self.send_header('Content-Length', str(len(body)))
            try:
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                # The desktop window can close while a hardware probe is in flight.
                self.close_connection = True

        def trusted(self):
            host = self.headers.get('Host', '')
            allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            origin = self.headers.get('Origin')
            return host in allowed and (not origin or origin in {'http://' + h for h in allowed})

        def do_GET(self):
            if not self.trusted(): return self.send({'error': '无效来源'}, 403)
            try:
                self.path = self.path.split('?', 1)[0]   # 路由只认路径，query 单存
                self._query = self.path.split('?', 1)[1] if '?' in self.path else ''
                if self.path == '/api/motion/status':
                    from backend import motion_pack as _mp
                    return self.send(_mp.status(studio.root))
                if self.path.startswith('/api/gaussian/'):
                    token = self.headers.get('X-Studio-Token', '')
                    if not token.isascii() or not secrets.compare_digest(token, studio.token):
                        return self.send({'error': '请刷新页面后重试'}, 403)
                    if self.path == '/api/gaussian/status':
                        return self.send(gaussian.history())
                    parts = self.path.split('/')
                    if len(parts)==5:
                        try:
                            return self.send(gaussian.artifact(parts[3], parts[4]), mime='application/octet-stream')
                        except ValueError as exc:
                            return self.send({'error': str(exc)}, 404)
                    return self.send({'error': '无效请求'},404)
                if self.path.startswith('/perform/'):
                    root = (studio.root / 'ui' / 'perform').resolve()
                    file = (root / self.path[len('/perform/'):]).resolve()
                    types = {'.js':'application/javascript','.html':'text/html','.css':'text/css',
                             '.task':'application/octet-stream','.wasm':'application/wasm'}
                    if not file.is_relative_to(root) or not file.is_file() or file.suffix not in types:
                        return self.send({'error':'资源不存在'},404)
                    return self.send(file.read_bytes(), mime=types[file.suffix])
                if self.path == '/api/ping':
                    # 免鉴权探活：前端据此区分"服务器没连上"和"点了没反应"
                    return self.send({'ok': True, 'app': 'forgeform-studio',
                                      'version': (studio.root / 'VERSION').read_text(
                                          encoding='utf-8').strip(),
                                      'ts': __import__('time').time()})
                if self.path == '/api/status': return self.send(studio.status())
                if self.path == '/api/version': return self.send(studio.version_check())
                if self.path == '/api/diagnostic-share': return self.send(studio.diagnostic_status())
                if self.path == '/api/memory-cleanup': return self.send(studio.memory_cleanup_status())
                if self.path == '/api/hardware': return self.send(studio.hardware())
                if self.path == '/api/purge-plan': return self.send(studio.purge_plan())
                # 2026-12-07 (v4.6.9): 卸载前先告诉用户「哪一份被卸载」。
                # 开发副本 D:\ForgeForm-oss 与安装副本 D:\ForgeForm 可能同时存在，
                # 从前端猜不到自己在哪个 Studio 里点按钮，误卸过（点安装版、实际是开发版）。
                if self.path == '/api/uninstall-plan': return self.send(studio.uninstall_plan())
                if self.path == '/api/firstrun':
                    # 三条链就绪度 + 候选路径（给"一键开始"用）
                    from backend import firstrun
                    return self.send(firstrun.status())
                if self.path == '/api/doctor':
                    # 环境 + 网络自检（联网约 10 秒；?offline=1 只查本地）
                    from urllib.parse import parse_qs
                    q = parse_qs(getattr(self, '_query', '') or '')
                    offline = q.get('offline', ['0'])[0] in ('1', 'true', 'yes')
                    from backend import netcheck
                    env = netcheck.env_checks()
                    out = {'env': env,
                           'bad': [e['name'] for e in env if not e['ok']]}
                    if not offline:
                        net = netcheck.probe_all()
                        out['net'] = {k: net.get(k) for k in ('pypi', 'github', 'hf')}
                        out['picks'] = {'pypi': netcheck.pick_pypi(),
                                        'github': netcheck.pick_github(),
                                        'hf': netcheck.pick_hf()}
                    return self.send(out)
                if self.path == '/api/location':
                    # 安装位置：当前在哪、推荐在哪、模型放哪
                    from backend import location as _loc
                    return self.send(_loc.report())
                if self.path == '/api/keys':
                    from backend import secrets as _sec
                    return self.send({'keys': _sec.list_api_keys(),
                                      'crypto': _sec.backend_name(),
                                      'weak': _sec.is_weak(),
                                      'default_ttl_days': _sec.DEFAULT_TTL_DAYS})
                if self.path == '/api/cloud':
                    from backend import cloud
                    return self.send(cloud.status())
                if self.path == '/api/maintenance':
                    from backend import maintenance as mt
                    return self.send({'status': mt.status(), 'plan': mt.plan(),
                                      'summary': mt.retention_report()})
                if self.path == '/api/catalog': return self.send({'models': studio.catalog(), 'config': {
                    'stages': studio.config().get('stages', {}), 'backend': studio.config().get('backend', {})}})
                if self.path in ('/', '/index.html'):
                    html = (studio.root / 'ui/studio.html').read_text(encoding='utf-8')
                    ver = '3.0.0'
                    try:
                        ver = (studio.root / 'VERSION').read_text(encoding='utf-8').strip()
                    except Exception:
                        pass
                    from ui.brand import brand_head
                    html = html.replace('</head>', brand_head() + '</head>', 1)
                    html = html.replace('__TOKEN__', studio.token).replace('__VERSION__', ver)
                    return self.send(html.encode(), mime='text/html')
                if self.path.split('?')[0] in ('/studio.css', '/studio.js'):
                    # 2026-11-16：支持 /studio.js?v=3.7.0 这种查询串。
                    # 加版本号的目的是**升级后不吃旧缓存** —— 用户换个版本
                    # 打开还是旧 JS，就会出现"点了没反应"（事件绑在旧代码上）。
                    _name = self.path.split('?')[0].lstrip('/')
                    p = studio.root / 'ui' / _name
                    return self.send(p.read_bytes(), mime='text/css' if p.suffix == '.css' else 'text/javascript')
                return self.send({'error': '未找到'}, 404)
            except Exception as exc:
                self.send({'error': str(exc)}, 500)

        def do_POST(self):
            token = self.headers.get('X-Studio-Token', '')
            if (not self.trusted() or not token.isascii()
                    or not secrets.compare_digest(token, studio.token)):
                return self.send({'error': '请刷新页面后重试'}, 403)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if self.path == '/api/motion/ensure':
                    from backend import motion_pack as _mp
                    self.close_connection = True
                    self.connection.settimeout(180)
                    try:
                        return self.send(_mp.ensure(studio.root))
                    except ValueError as exc:
                        return self.send({'error': str(exc)}, 400)
                if self.path == '/api/gaussian/start':
                    self.close_connection = True
                    self.connection.settimeout(60)
                    try:
                        return self.send(gaussian.start(self.rfile, size,
                            float(self.headers.get('X-Clip-Start', 0)),
                            float(self.headers.get('X-Clip-Duration', 6)),
                            self.headers.get('X-Quality', 'fast'),
                            self.headers.get('X-Mode', 'object')))
                    except ValueError as exc:
                        return self.send({'error': str(exc)},400)
                if not 0 <= size <= 16384: raise ValueError('请求过大')
                data = json.loads(self.rfile.read(size) or b'{}')
                if self.path == '/api/gaussian/cancel':
                    return self.send(gaussian.cancel(data.get('id')))
                if self.path.startswith('/api/extreme/'):
                    if not isinstance(data, dict):
                        raise ValueError('请求无效')
                    mode = studio.extreme
                    if self.path == '/api/extreme/preview': result = mode.preview()
                    elif self.path == '/api/extreme/status': result = mode.status()
                    elif self.path == '/api/extreme/apply': result = mode.apply(data)
                    elif self.path == '/api/extreme/restore': result = mode.restore()
                    else: return self.send({'error': '未找到'}, 404)
                elif self.path == '/api/scan': result = studio.start_job('检测硬件与已有环境', lambda: studio.scan(data.get('model_root', '')))
                elif self.path == '/api/install': result = studio.start_job('准备安装方案', lambda: studio.install(data.get('key', ''), data.get('llm', '')), kind='install', install_intent=(data.get('key', ''), data.get('llm', '')))
                elif self.path == '/api/pause': result = studio.pause()
                elif self.path == '/api/resume': result = studio.resume_install()
                elif self.path == '/api/runtime': result = studio.start_job('安装基础环境', studio.runtime_install)
                elif self.path == '/api/update': result = studio.start_job('更新铸想', studio.version_update)
                # ★ 2026-12-08（笔记本 #118 实测）：这里原来写的是 `post_data`，
                #   而本函数解析请求体得到的变量叫 `data` —— 点「一键卸载」的瞬间
                #   抛 NameError，Studio 回 500，**一个文件都不删**。
                #   陷阱：lambda 是延迟求值，NameError 发生在 start_job 的工作线程里，
                #   单测只要不打这个路由就永远看不到。见 tests/test_uninstall_route.py。
                elif self.path == '/api/uninstall': result = studio.start_job('卸载铸想', lambda: studio.uninstall_full(data))
                elif self.path == '/api/diagnostic-share': result = studio.diagnostic_enable(data)
                elif self.path == '/api/diagnostic-upload': result = studio.diagnostic_upload()
                elif self.path == '/api/memory-cleanup': result = studio.set_memory_cleanup(data)
                elif self.path == '/api/launch': result = studio.start_job('启动创作空间', studio.launch)
                elif self.path == '/api/firstrun':
                    # mode: auto（默认，自己挑最快的） / 指定某个候选 key
                    #
                    # 关键：如果挑中的方案**需要下载**，这里直接把下载作业开起来，
                    # 而不是"告诉用户去另一个页面点开始"。用户点一次就够 ——
                    # 界面此刻已经能用，下载在后台跑，跑完再自动应用配置。
                    from backend import firstrun
                    mode = (data.get('mode') or 'auto').strip()
                    with _installation_lock(studio.root):
                        result = firstrun.auto() if mode == 'auto' else firstrun.apply(mode)
                    if (result.get('need_download') and result.get('ok')
                            and data.get('start_download', True)
                            and studio.job.get('status') not in ('running', 'queued')):
                        prof = result.get('profile') or 'starter'
                        job = studio.start_job(f'下载 {result.get("name") or prof}',
                                               lambda: studio.quick_install(prof, data.get("launch", False)), kind='install', install_intent=(prof, ''))
                        result['download_started'] = bool(job)
                        result['download_profile'] = prof
                    result['status'] = firstrun.status()
                    if (data.get('launch') and result.get('key') == 'ui-only'
                            and result.get('ok') and not result.get('need_download')):
                        missing = []
                        if not (studio.root / '.venv' / '.deps-ok').is_file():
                            missing.append('基础环境')
                        if not (studio.root / 'config.json').is_file():
                            missing.append('配置文件')
                        if missing:
                            return self.send({'ok': False, 'key': 'ui-only',
                                'error': '创作界面尚未启动：缺少' + '、'.join(missing)
                                + '。请先在「安装与环境」中安装基础环境并完成配置。'}, 409)
                    if data.get('launch') and result.get('ok') and not result.get('need_download'):
                        studio.launch()
                    result['ok'] = bool(result.get('ok', True))
                    return self.send(result)
                elif self.path == '/api/location':
                    # 应用自动选择（只改"模型放哪"，不动程序本体）
                    from backend import location as _loc
                    result = _loc.apply()
                    result['report'] = _loc.report()
                elif self.path == '/api/keys':
                    # 动作：issue / revoke / delete / delete-all
                    from backend import secrets as _sec
                    act = (data.get('action') or 'list').strip()
                    out = {'ok': True}
                    if act == 'issue':
                        # ttl=0 表示永久，不能写 `data.get('ttl') or 默认值`
                        # —— 0 是 falsy，会被悄悄改成 90 天（实测踩到）。
                        _ttl = data.get('ttl')
                        _ttl = _sec.DEFAULT_TTL_DAYS if _ttl is None else int(_ttl)
                        rec = _sec.issue_api_key(data.get('label') or 'default',
                                                 ttl_days=_ttl)
                        out['token'] = rec['token']   # 只回这一次
                        out['id'] = rec['id']
                        out['expires_at'] = rec['expires_at']
                    elif act == 'revoke':
                        out['count'] = _sec.revoke_api_key(key_id=data.get('id') or '')
                    elif act == 'delete':
                        out['deleted'] = _sec.delete_api_key(data.get('id') or '')
                    elif act == 'delete-all':
                        out['count'] = _sec.delete_all_api_keys()
                    else:
                        return self.send({'error': '未知操作'}, 400)
                    out['keys'] = _sec.list_api_keys()
                    result = out
                elif self.path == '/api/cloud':
                    # 写云端配置 / 存 key。key 走 DPAPI 加密，不回显。
                    from backend import cloud
                    from backend import secrets as _sec_store
                    use = (data.get('use') or '').strip()
                    if data.get('key'):
                        _sec_store.put_secret(data.get('key_name') or use, data['key'])
                    cfg = studio.config()
                    cloud_cfg = cfg.setdefault('cloud', {})
                    cloud_cfg.setdefault('enabled', True)
                    if use:
                        section = cloud_cfg.setdefault(use, {})
                        for k in ('provider', 'base_url', 'model', 'key_name',
                                  'mode', 'timeout'):
                            if data.get(k) is not None:
                                section[k] = data[k]
                        section['enabled'] = bool(data.get('enabled', True))
                    with _installation_lock(studio.root):
                        save_config(studio.root, {'cloud': cloud_cfg})
                    result = {'ok': True, 'cloud': cloud.status()}
                elif self.path == '/api/maintenance':
                    from backend import maintenance as mt
                    result = mt.run(apply=bool(data.get('apply')))
                elif self.path == '/api/calibrate':
                    # 2026-11-15：本机实测校准。deep=true 才跑完整链路（出图/建模/STL，
                    # 几分钟，要求模型已装且显存空闲）；默认只测对话吞吐（约 2 秒）。
                    _deep = bool(data.get('deep'))
                    _argv = [studio.python, '-u', str(studio.root / 'tools' / 'calibrate.py')]
                    _argv += [] if _deep else ['--quick']
                    result = studio.start_job('完整实跑校准' if _deep else '校准对话吞吐',
                                              lambda: studio.command(_argv))
                elif self.path == '/api/cancel': result = studio.cancel()
                elif self.path == '/api/config': result = studio.configure(data)
                elif self.path == '/api/remove': result = studio.remove_model(data.get('id', ''))
                elif self.path == '/api/purge': result = studio.start_job('删除铸想数据', lambda: studio.purge(data.get('scope', 'all')))
                else: return self.send({'error': '未找到'}, 404)
                return self.send(result)
            except (ValueError, RuntimeError) as exc:
                return self.send({'error': str(exc)}, 400)
            except Exception as exc:
                return self.send({'error': str(exc)}, 500)
        def log_message(self, *_): pass
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)

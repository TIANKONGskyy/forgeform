"""One-shot, local Studio memory mode. Never write startup or service configuration."""
import ctypes
from ctypes import wintypes as wt
import gc
import secrets
from . import extreme_services as services
import sys
import threading
import time
from pathlib import Path

# Keep launchers, compute, remote access and OS surfaces out of the close list.
_PROTECTED = set("""
explorer shellexperiencehost startmenuexperiencehost applicationframehost searchhost
taskmgr systemsettings securityhealthsystray textinputhost sihost ctfmon dwm
windowsterminal cmd conhost powershell pwsh openconsole python pythonw py node
java javaw wsl wslhost mstsc msrdc anydesk rustdesk teamviewer parsecd
msedgewebview2 webviewhost ollama llama-server comfyui nvidia-smi
mintty alacritty wezterm tabby hyper kitty hipstray 360tray radeonsoftware
kaspersky mcafee norton avast avg bitdefender eset vncviewer nomachine splashtop
""".split())
_EFFECTS = {0x1042: '窗口动画', 0x1002: '菜单动画', 0x1004: '下拉列表动画',
            0x1016: '工具提示动画'}
# GET and SET are consecutive. Neither SPIF_UPDATEINIFILE nor a registry write is used.


def _ps():
    try:
        import psutil
        return psutil
    except ImportError:
        raise RuntimeError('请先在「安装与环境」中安装铸想运行环境。') from None


def _eligible(name, exe, host):
    stem = Path(name).stem.lower()
    if not exe or stem in _PROTECTED or any(tag in stem for tag in (
            'forgeform', '铸想', 'zykt', 'comfy', 'ollama', 'llama', 'codex', 'deepseek harness',
            'security', 'antivirus', 'defender', 'vpn', 'remote', 'sunlogin',
            'todesk', 'installer', 'setup', 'update', 'nvidia', 'amdsoftware',
            '360', 'hips', 'radeon', 'kaspersky', 'mcafee', 'norton', 'avast',
            'bitdefender', 'eset', 'vnc', 'nomachine', 'splashtop')):
        return False
    if not host and stem in {'chrome', 'msedge', 'firefox', 'brave', 'opera', 'vivaldi', 'browser', '360chrome', 'arc'}:
        return False
    path = Path(exe)
    return not any(x.lower() in ('windows', 'windowsapps', 'windows defender', 'windows nt',
                                  'forgeform', 'forgeform-oss', '铸想') for x in path.parts)


def _windows(desktop):
    ps = _ps()
    current = ps.Process()
    owner = current.username()
    excluded = {p.pid for p in current.parents() + current.children(recursive=True)} | {current.pid}
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    user.GetWindow.argtypes = (wt.HWND, wt.UINT)
    user.GetWindow.restype = wt.HWND
    user.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
    user.IsWindowVisible.argtypes = user.IsWindowEnabled.argtypes = (wt.HWND,)
    user.GetWindowTextLengthW.argtypes = (wt.HWND,)
    user.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
    def session(pid):
        value = wt.DWORD()
        return value.value if kernel.ProcessIdToSessionId(pid, ctypes.byref(value)) else None
    sid = session(current.pid)
    if not sid:
        raise RuntimeError('请在 Windows 交互桌面打开铸想。')
    items = {}
    callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    @callback
    def visit(hwnd, _):
        if (not user.IsWindowVisible(hwnd) or not user.IsWindowEnabled(hwnd)
                or user.GetWindow(hwnd, 4) or user.GetWindowLongW(hwnd, -20) & 0x80
                or not user.GetWindowTextLengthW(hwnd)):
            return True
        pid = wt.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in excluded or session(pid.value) != sid:
            return True
        try:
            proc = ps.Process(pid.value)
            with proc.oneshot():
                name = proc.name()
                if proc.username() != owner or not _eligible(name, proc.exe(), desktop):
                    return True
                if any(a.pid == current.pid for a in proc.parents()):
                    return True
                key = (pid.value, proc.create_time(), name)
                items.setdefault(key, {'name': name, 'rss': proc.memory_info().rss, 'windows': set()})['windows'].add(hwnd)
        except (ps.Error, OSError):
            pass
        return True
    if not user.EnumWindows(visit, 0):
        raise RuntimeError('无法读取当前桌面的窗口列表。')
    return items


def _close(hwnd, key):
    user = ctypes.WinDLL('user32', use_last_error=True)
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    if pid.value != key[0] or not user.IsWindowEnabled(wt.HWND(hwnd)):
        return False
    # SC_CLOSE follows the normal title-bar close path, including save dialogs.
    return bool(user.PostMessageW(wt.HWND(hwnd), 0x0112, 0xF060, 0))


def _effect(code, enabled=None):
    spi = ctypes.windll.user32.SystemParametersInfoW
    if enabled is None:
        value = wt.BOOL()
        if spi(code, 0, ctypes.byref(value), 0):
            return bool(value.value)
        return None
    return bool(spi(code + 1, 0, ctypes.c_void_p(int(enabled)), 0))


def _release(config):
    from .idle_watchdog import _free, _ports
    from .resource_policy import allow_shared_release, comfy_queue_idle
    if not allow_shared_release():
        return '按模型常驻设置保留缓存'
    count = sum(1 for p in _ports(config) if comfy_queue_idle(p) and _free(p, timeout=3))
    return f'已向 {count} 个空闲建模服务请求释放缓存' if count else '没有可安全释放的空闲建模服务'


def _trim_self():
    gc.collect()
    handle = ctypes.c_void_p(-1)
    return bool(ctypes.windll.psapi.EmptyWorkingSet(handle))


# Reclaim resident pages, without closing tray apps or Windows hosts.
_TRIMMABLE = set("""
widgets.exe widgetservice.exe gamebar.exe gamebarftserver.exe
phoneexperiencehost.exe yourphone.exe crossdeviceservice.exe
ms-teams.exe teams.exe slack.exe discord.exe spotify.exe steamwebhelper.exe
wechat.exe weixin.exe qq.exe onedrive.exe
""".split())


def _background():
    ps = _ps()
    me = ps.Process()
    owner = me.username()
    kernel = ctypes.windll.kernel32
    def session(pid):
        sid = wt.DWORD()
        return sid.value if kernel.ProcessIdToSessionId(pid, ctypes.byref(sid)) else None
    sid = session(me.pid)
    found = {}
    for proc in ps.process_iter(['name']):
        name = proc.info['name'] or ''
        if name.lower() not in _TRIMMABLE or not sid or session(proc.pid) != sid:
            continue
        try:
            if proc.username() == owner:
                found[(proc.pid, proc.create_time())] = name
        except ps.Error:
            continue
    return found


def _trim_background(original):
    current = _background()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = wt.HANDLE
    count = 0
    for key, name in original.items():
        if current.get(key) != name:
            continue
        # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA
        handle = kernel.OpenProcess(0x1100, False, key[0])
        if handle:
            try:
                if _ps().Process(key[0]).create_time() == key[1]:
                    count += bool(ctypes.windll.psapi.EmptyWorkingSet(wt.HANDLE(handle)))
            except _ps().Error:
                pass
            finally:
                kernel.CloseHandle(wt.HANDLE(handle))
    return count


def _available():
    return _ps().virtual_memory().available


class ExtremeMode:
    def __init__(self, studio, desktop=False):
        self.studio = studio
        self.desktop = desktop
        self.lock = threading.RLock()
        self.plan = None
        self.changed = set()
        self.stopped = {}
        self.result = None

    def status(self):
        with self.lock:
            return {'active': self.result is not None, 'result': self.result}

    def preview(self):
        with self.lock:
            if self.result is not None:
                return self.status()
            if sys.platform != 'win32':
                raise RuntimeError('极致模式仅支持 Windows。')
            items = _windows(self.desktop)
            choices = {secrets.token_hex(8): (key, dict(info, windows=frozenset(info["windows"])))
                       for key, info in items.items()}
            effects = [code for code in _EFFECTS if _effect(code)]
            ticket = secrets.token_urlsafe(24)
            background = _background()
            snapshot = services.candidates()
            self.plan = (ticket, time.monotonic(), choices, effects, background, snapshot)
            return {'ticket': ticket, 'available': _available(), 'desktop': self.desktop,
                    'background': sorted(set(background.values())), 'services': services.rows(snapshot),
                    'effects': [_EFFECTS[c] for c in effects],
                    'apps': sorted([{'id': k, 'name': info['name'], 'rss': info['rss'],
                                     'count': len(info['windows'])} for k, (_, info) in choices.items()],
                                   key=lambda x: -x['rss'])}

    def apply(self, data):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError('正在处理，请稍候。')
        try:
            if (not self.plan or self.result is not None or data.get('confirm') is not True
                    or data.get('ticket') != self.plan[0] or time.monotonic() - self.plan[1] > 120):
                raise ValueError('清单已过期，请重新打开极致模式。')
            _, _, choices, effects, background, snapshot = self.plan
            selected = data.get('apps')
            if not isinstance(selected, list) or any(type(x) is not str or x not in choices for x in selected):
                raise ValueError('应用清单已变化，请重新确认。')
            requested = data.get('services', [])
            if not isinstance(requested, list) or any(type(n) is not str or n not in snapshot for n in requested):
                raise ValueError('服务清单已变化，请重新确认。')
            chosen = {n: pid for n, pid in snapshot.items() if n in requested}
            if self.studio.job.get('status') in ('running', 'queued', 'cancelling', 'pausing'):
                raise RuntimeError('请等当前安装或维护任务完成。')
            self.plan = None
            before = _available()
            # Authorization comes before any application, visual or memory changes.
            self.stopped, pending = services.pause(chosen)
            sent, skipped, notes = [], [], []
            self.result = {'before': before, 'after': before, 'sent': sent, 'skipped': skipped, 'notes': notes}
            self.result['services'] = [n for n in self.stopped if n not in pending]
            self.result['pending'] = pending
            self.result['unchanged'] = [n for n in chosen if n not in self.stopped]
            current = _windows(self.desktop)
            for choice in dict.fromkeys(selected):
                key, info = choices[choice]
                windows = current.get(key, {}).get('windows', set())
                if not windows or windows != info['windows']:
                    skipped.append(info['name'])
                    continue
                ok = [_close(h, key) for h in windows]
                (sent if all(ok) else skipped).append(info['name'])
            if data.get('effects') is True:
                for code in effects:
                    if _effect(code) and _effect(code, False):
                        self.changed.add(code)
                notes.append(f'临时关闭 {len(self.changed)} 项 Windows 动画')
            if data.get('cache') is True:
                try:
                    notes.append(_release(self.studio.config()))
                except Exception:
                    notes.append('未能释放模型缓存，已保留现有任务')
            if sent:
                time.sleep(1.4)
            if background and data.get('background') is True:
                try:
                    count = _trim_background(background)
                    notes.append(f'已向 {count} 个后台进程请求回收驻留内存')
                except (OSError, _ps().Error):
                    notes.append('部分后台内存无法回收')
            try:
                if _trim_self():
                    notes.append('已回收工作台空闲内存')
            except OSError:
                notes.append('系统未允许回收工作台内存')
            self.result['after'] = _available()
            return self.status()
        finally:
            self.lock.release()

    def restore(self):
        with self.lock:
            self.plan = None
            self.stopped = services.resume(self.stopped)
            if self.stopped:
                if self.result:
                    self.result['services'] = list(self.stopped)
                    self.result['pending'] = []
                raise RuntimeError('尚未恢复 ' + '、'.join(self.stopped) + '，请重试或重启 Windows。')
            for code in tuple(self.changed):
                if _effect(code) or _effect(code, True):
                    self.changed.remove(code)
            if self.changed:
                raise RuntimeError('部分动画未恢复，请重试或重新登录 Windows。')
            self.result = None
            return self.status()

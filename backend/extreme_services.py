"""Temporary Windows service reductions. No change to boot configuration."""
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import time

# High byte distinguishes the helper result from ordinary process exit codes.
_RESULT_TAG = 0x41000000
_RESULT_MASK = 0x00ffffff

# Fixed identifiers. Never allow browser-supplied service or command text.
CATALOG = {
    'WSearch': ('Windows 搜索索引', '文件和邮件搜索可能变慢'),
    'SysMain': ('应用预加载', '再次启动其他软件可能变慢'),
    'CDPSvc': ('跨设备连接', '附近共享和跨设备接续可能中断'),
    'TrkWks': ('分布式链接跟踪', '移动文件后，快捷方式可能无法跟踪新位置'),
    'MapsBroker': ('离线地图管理', '暂停离线地图更新'),
    'WMPNetworkSvc': ('媒体库网络共享', '其他设备暂时无法浏览共享媒体'),
    'XblGameSave': ('Xbox 存档同步', '暂缓游戏存档云同步'),
    'ShellHWDetection': ('移动设备自动播放', '插入 U 盘后可能没有自动播放提示'),
    'FontCache': ('字体缓存', '首次打开文档可能变慢，系统可能按需重启'),
    'WpnService': ('Windows 推送通知', '应用的推送提醒可能延迟'),
    'XboxGipSvc': ('Xbox 配件管理', '控制器和游戏配件暂时不可用'),
    'XboxNetApiSvc': ('Xbox 联机游戏', '游戏联机功能暂时不可用'),
    'RetailDemo': ('零售演示', '暂停商店展示内容'),
    'Fax': ('传真服务', '暂时无法收发传真'),
    'stisvc': ('扫描仪图像采集', '扫描仪和相机导入可能中断'),
    'lfsvc': ('地理位置', '依赖定位的应用可能无法更新位置'),
    'SSDPSRV': ('局域网媒体设备发现', '可能暂时找不到投屏或媒体设备'),
    'FDResPub': ('网络设备发布', '其他设备可能找不到这台电脑的共享资源'),
    'PhoneSvc': ('手机通话集成', '手机联动通话可能中断'),
    'SharedRealitySvc': ('混合现实空间数据', '混合现实应用可能暂时不可用'),
}


def _can_stop(name):
    # Check SERVICE_ACCEPT_STOP and active dependents without requesting write access.
    api = ct.WinDLL('advapi32', use_last_error=True)
    api.OpenSCManagerW.restype = api.OpenServiceW.restype = wt.HANDLE
    manager = api.OpenSCManagerW(None, None, 1)
    if not manager:
        return False
    handle = None
    try:
        handle = api.OpenServiceW(wt.HANDLE(manager), name, 0x04 | 0x08)
        if not handle:
            return False
        status = (wt.DWORD * 7)()
        if not api.QueryServiceStatus(wt.HANDLE(handle), ct.byref(status)):
            return False
        if status[1] != 4 or not status[2] & 1:
            return False
        needed, count = wt.DWORD(), wt.DWORD()
        return bool(api.EnumDependentServicesW(wt.HANDLE(handle), 1, None, 0,
                                                ct.byref(needed), ct.byref(count))) and not count.value
    finally:
        if handle:
            api.CloseServiceHandle(wt.HANDLE(handle))
        api.CloseServiceHandle(wt.HANDLE(manager))


def candidates():
    import psutil
    items = {}
    for name in CATALOG:
        try:
            service = psutil.win_service_get(name)
            pid = service.pid()
            if pid and service.start_type() == 'automatic' and _can_stop(name):
                items[name] = pid
        except (psutil.Error, OSError):
            continue
    return items


def rows(snapshot):
    return [dict(name=n, title=CATALOG[n][0], impact=CATALOG[n][1]) for n in snapshot]


class _ShellInfo(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('mask', wt.ULONG), ('hwnd', wt.HWND),
                ('verb', wt.LPCWSTR), ('file', wt.LPCWSTR), ('params', wt.LPCWSTR),
                ('directory', wt.LPCWSTR), ('show', ct.c_int), ('instance', wt.HINSTANCE),
                ('idlist', ct.c_void_p), ('klass', wt.LPCWSTR), ('key', wt.HKEY),
                ('hotkey', wt.DWORD), ('icon', wt.HANDLE), ('process', wt.HANDLE)]


def _powershell():
    buf = ct.create_unicode_buffer(32768)
    n = ct.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < n < len(buf):
        raise RuntimeError('无法定位 Windows 系统目录。')
    return Path(buf.value) / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'


def _script(snapshot, restore):
    # The elevated process only receives constants and integer PIDs, never a file
    # in a user-writable directory. Return accepted operations as an exit bitmask.
    if len(CATALOG) > _RESULT_MASK.bit_length():
        raise ValueError('服务数量超出结果位数。')
    if not snapshot or set(snapshot) - CATALOG.keys():
        raise ValueError('未知的服务。')
    if any(type(p) is not int or not 0 < p <= 0xffffffff for p in snapshot.values()):
        raise ValueError('服务状态无效。')
    entries = ','.join(f"@{{n='{n}';p={snapshot[n]};b={1 << i}}}"
                       for i, n in enumerate(CATALOG) if n in snapshot)
    action = ("if($s.State -eq 'Stopped'){$r=$s.StartService()}else{continue}" if restore else
              "if($s.State -eq 'Running' -and $s.AcceptStop -and $s.ProcessId -eq $item.p)"
              "{$r=$s.StopService()}else{continue}")
    return ("$ErrorActionPreference='Stop';$code=" + str(_RESULT_TAG) + ";foreach($item in @(" + entries + ")){try{"
            "$s=[wmi]('Win32_Service.Name='+[char]39+$item.n+[char]39);"
            "if($s.StartMode -ne 'Auto'){continue};" + action +
            ";if($r.ReturnValue -eq 0){$code=$code -bor $item.b}}catch{continue}};exit $code")


def _elevate(snapshot, restore):
    exe = _powershell()
    info = _ShellInfo()
    info.size = ct.sizeof(info)
    info.mask = 0x40 | 0x100  # keep process handle, synchronous launch on a server thread
    info.verb = 'runas'
    info.file = str(exe)
    info.directory = str(exe.parent)
    info.params = '-NoLogo -NoProfile -NonInteractive -Command "' + _script(snapshot, restore) + '"'
    info.show = 0
    shell = ct.WinDLL('shell32', use_last_error=True)
    if not shell.ShellExecuteExW(ct.byref(info)):
        if ct.get_last_error() == 1223:
            raise RuntimeError('已取消管理员授权。可取消勾选服务后重试，或稍后重新授权。')
        raise RuntimeError('无法申请管理员权限。请取消勾选服务后重试。')
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    handle = wt.HANDLE(info.process)
    try:
        code = wt.DWORD()
        if (not handle or kernel.WaitForSingleObject(handle, 0xffffffff) != 0
                or not kernel.GetExitCodeProcess(handle, ct.byref(code))
                or (code.value & ~_RESULT_MASK) != _RESULT_TAG):
            raise RuntimeError('Windows 未返回服务操作结果，请检查服务状态或重启电脑。')
        return {name for i, name in enumerate(CATALOG) if code.value & (1 << i) and name in snapshot}
    finally:
        if handle:
            kernel.CloseHandle(handle)


def _state(name):
    import psutil
    try:
        return psutil.win_service_get(name).status()
    except (psutil.Error, OSError):
        return 'unknown'


def _wait(names, target):
    remaining = set(names)
    deadline = time.monotonic() + 8
    while remaining:
        remaining = {n for n in remaining if _state(n) != target}
        if not remaining or time.monotonic() >= deadline:
            break
        time.sleep(.2)
    return remaining


def pause(snapshot):
    if not snapshot:
        return {}, []
    current = candidates()
    eligible = {n: pid for n, pid in snapshot.items() if current.get(n) == pid}
    accepted = _elevate(eligible, False) if eligible else set()
    pending = _wait(accepted, 'stopped')
    # Keep pending stops for recovery, but never report them as confirmed stops.
    return {n: snapshot[n] for n in snapshot if n in accepted}, sorted(pending)


def resume(snapshot):
    if not snapshot:
        return {}
    need = {n: pid for n, pid in snapshot.items() if _state(n) != 'running'}
    if need:
        if any(_state(n) == 'stop_pending' for n in need):
            _wait(need, 'stopped')
        stopped = {n: pid for n, pid in need.items() if _state(n) == 'stopped'}
        if stopped:
            _elevate(stopped, True)
        remaining = _wait(need, 'running')
        return {n: need[n] for n in remaining}
    return {}

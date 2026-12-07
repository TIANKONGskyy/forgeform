# -*- coding: utf-8 -*-
"""Windows 提交内存（commit）预算检查（2026-12-05 现场 0xC0000005）。

背景
----
验证环境用 job object 把进程提交内存限到 12 GB（`CAPS {"process_commit_gib": 12}`）。
hy3dgen 加载 2mini 权重时：权重文件 3.56 GB 会整份读进 CPU，CUDA context 的宿主内存
也计入提交；超过上限后 torch/safetensors 的原生分配不检查返回值，拿到空指针继续写，
于是表现为进程级 `0xC0000005`，日志里没有任何 traceback。

这里只做"提前算账 + 给可执行建议"：
  · 系统上限用 GlobalMemoryStatusEx；
  · **job 上限**用 QueryInformationJobObject（验证环境就是靠它压到 12 GB 的，
    GlobalMemoryStatusEx 看不到）；
  · 量不到数据时返回 None，调用方按"放行"处理，不能因为量不到就拦住用户。
"""
from __future__ import annotations

import ctypes
import os
import re
from pathlib import Path
from dataclasses import dataclass

GB = 1024 ** 3


@dataclass
class CommitInfo:
    limit_gb: float
    available_gb: float
    used_gb: float


def _process_commit_gb() -> float:
    """当前进程已提交的内存（GB）。job 的 process 限制看的就是这个量级。"""
    try:
        import psutil
        return round(psutil.Process().memory_info().private / GB, 2)
    except Exception:
        return 0.0


def _job_commit_limit() -> float | None:
    """进程所属 job 的 ProcessMemoryLimit（GB）；没有限制返回 None。"""
    if os.name != "nt":
        return None
    try:
        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                        ("WriteOperationCount", ctypes.c_ulonglong),
                        ("OtherOperationCount", ctypes.c_ulonglong),
                        ("ReadTransferCount", ctypes.c_ulonglong),
                        ("WriteTransferCount", ctypes.c_ulonglong),
                        ("OtherTransferCount", ctypes.c_ulonglong)]

        class BASIC_LIMIT(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                        ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", ctypes.c_ulong),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", ctypes.c_ulong),
                        ("Affinity", ctypes.c_void_p),
                        ("PriorityClass", ctypes.c_ulong),
                        ("SchedulingClass", ctypes.c_ulong)]

        class EXTENDED_LIMIT(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC_LIMIT),
                        ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        info = EXTENDED_LIMIT()
        ok = ctypes.windll.kernel32.QueryInformationJobObject(
            None, 9, ctypes.byref(info), ctypes.sizeof(info), None)
        if not ok:
            return None
        limit = int(info.ProcessMemoryLimit)
        return round(limit / GB, 2) if limit > 0 else None
    except Exception:
        return None


def _system_commit() -> CommitInfo | None:
    if os.name != "nt":
        return None
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None
        limit = stat.ullTotalPageFile / GB
        avail = stat.ullAvailPageFile / GB
        return CommitInfo(round(limit, 2), round(avail, 2), round(limit - avail, 2))
    except Exception:
        return None


def effective_limit(system: CommitInfo | None, job_limit_gb: float | None,
                    process_used_gb: float | None = None) -> CommitInfo | None:
    """取系统上限与 job 上限里更紧的那个（纯函数，方便单测）。"""
    if system is None:
        return None
    used = system.used_gb if process_used_gb is None else float(process_used_gb)
    if job_limit_gb and job_limit_gb > 0:
        limit = min(system.limit_gb, float(job_limit_gb))
        return CommitInfo(round(limit, 2), round(max(0.0, limit - used), 2), round(used, 2))
    return system


def _win_commit() -> CommitInfo | None:
    return effective_limit(_system_commit(), _job_commit_limit(), _process_commit_gb())


def checkpoint_gb(path: str) -> float:
    try:
        return os.path.getsize(path) / GB
    except OSError:
        return 0.0


def need_for_checkpoint(ckpt_gb: float, factor: float = 1.8, overhead_gb: float = 1.2) -> float:
    """加载一个 checkpoint 大概要多少提交内存。

    3.56 GB 的 2mini 权重 → 约 7.6 GB（权重 + 解包拷贝 + CUDA context + Python 基线）。
    """
    if ckpt_gb <= 0:
        return 0.0
    return round(ckpt_gb * factor + overhead_gb, 2)


def ensure_commit(need_gb: float, what: str = "模型", info: CommitInfo | None = None) -> CommitInfo | None:
    """提交内存不够就抛一个能看懂的错，而不是等原生层 AV。"""
    # 2026-12-07 本机开关：runtime/allow-low-commit 存在时跳过预检。
    # 只在"页�面文件还没扩容生效"的过渡期用；测试环境（PYTEST_CURRENT_TEST）自动失效，
    # 保证测试仍然验证真实守卫。
    try:
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            _flag = Path(__file__).resolve().parent.parent / "runtime" / "allow-low-commit"
            if _flag.is_file():
                print(f"[memory] ⚠️ 已跳过提交内存预检（runtime/allow-low-commit）：{what} "
                      f"需要约 {need_gb:.1f} GB", flush=True)
                return info or _win_commit()
    except Exception:
        pass
    info = info or _win_commit()
    if info is None or need_gb <= 0:
        return info
    if info.available_gb + 1e-9 < need_gb:
        raise RuntimeError(
            f"{what}需要约 {need_gb:.1f} GB 提交内存，当前只剩 {info.available_gb:.1f} GB"
            f"（上限 {info.limit_gb:.1f} GB，本进程已用 {info.used_gb:.1f} GB）。"
            f"请关闭其他程序后重试，或把建模精度降到「快速」；"
            f"若在受限环境里（job object 限制进程内存），需要调高上限。")
    return info


def friendly_memory_hint(err_text: str, action: str = "生成 3D") -> str | None:
    """把"提交内存不足"的技术错误翻成用户能照做的提示（2026-12-07 用户要求）。

    只在确实识别为内存问题时返回提示；其它错误返回 None，交给原错误路径 ——
    不要把"模型加载失败""网络超时"之类都糊成一句"清理内存"。
    """
    t = str(err_text or "")
    if not t:
        return None
    lower = t.lower()
    # 只认"真·内存不够"这几种说法。宁可漏判（原错误照样显示），也不要误判：
    # 把"图片不存在""网络超时""模型没装"统统糊成"清理内存"，用户会更懵。
    memory_markers = (
        "提交内存", "内存不足", "内存不够", "内存已满",
        "out of memory", "not enough memory", "requires more system memory",
        "cannot allocate memory", "unable to allocate",
        "defaultcpuallocator", "cuda error: out of memory",
    )
    if not any(m in lower or m in t for m in memory_markers):
        return None
    need = re.search(r"需要约\s*([\d.]+)\s*GB", t)
    avail = re.search(r"只剩\s*([\d.]+)\s*GB", t)
    limit = re.search(r"上限\s*([\d.]+)\s*GB", t)
    used = re.search(r"(?:本进程|整机)已用\s*([\d.]+)\s*GB", t)
    detail = ""
    if need or avail:
        detail = f"（需要约 {need.group(1) if need else '?'} GB，" \
                 f"现在只有 {avail.group(1) if avail else '?'} GB"
        if limit:
            detail += f"；整机上限 {limit.group(1)} GB、已用 {used.group(1) if used else '?'} GB"
        detail += "）"
    return (
        f"内存不够，这次没能生成{detail}。\n\n"
        "可以这样解决：\n"
        "① 关掉浏览器 / 游戏 / 其它大程序；\n"
        "② **重启「创作空间」**（关掉窗口，再双击桌面快捷方式）——"
        "能立刻收回上一次出图占着的内存；\n"
        f"③ 把画质换成「快速」再点一次「{action}」；\n"
        "④ 还是不行，就把 Windows 虚拟内存（页面文件）调大："
        "设置 → 系统 → 关于 → 高级系统设置 → 性能设置 → 高级 → 虚拟内存。\n\n"
        f"处理完再点一次「{action}」就行。"
    )

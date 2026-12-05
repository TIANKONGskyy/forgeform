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

"""Copy an explicitly selected registered asset as a Windows file-drop item."""
from __future__ import annotations

import ctypes
import os
import struct
from pathlib import Path


def _put_file_on_windows_clipboard(path: Path) -> None:
    if os.name != 'nt':
        raise RuntimeError('复制文件目前仅支持 Windows')
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    payload = struct.pack('<IiiII', 20, 0, 0, 0, 1) + (str(path) + '\0\0').encode('utf-16-le')
    memory = kernel32.GlobalAlloc(0x0002, len(payload))
    if not memory:
        raise ctypes.WinError(ctypes.get_last_error())
    owns_memory = True
    opened = False
    window = None
    try:
        address = kernel32.GlobalLock(memory)
        if not address:
            raise ctypes.WinError(ctypes.get_last_error())
        ctypes.memmove(address, payload, len(payload))
        kernel32.GlobalUnlock(memory)
        # EmptyClipboard assigns ownership to the window passed to OpenClipboard.
        # A NULL owner causes SetClipboardData to fail on Windows.
        window = user32.CreateWindowExW(0, 'STATIC', 'ForgeForm clipboard', 0,
                                        0, 0, 0, 0, None, None,
                                        kernel32.GetModuleHandleW(None), None)
        if not window:
            raise ctypes.WinError(ctypes.get_last_error())
        if not user32.OpenClipboard(window):
            raise RuntimeError('剪贴板正被其他程序使用，请重试')
        opened = True
        if not user32.EmptyClipboard() or not user32.SetClipboardData(15, memory):
            raise ctypes.WinError(ctypes.get_last_error())
        owns_memory = False
    finally:
        if opened:
            user32.CloseClipboard()
        if window:
            user32.DestroyWindow(window)
        if owns_memory:
            kernel32.GlobalFree(memory)


def copy_registered_file(asset_id: str) -> str:
    """Resolve only an asset in the index; never accept a client-supplied path."""
    from . import assets
    if not asset_id:
        raise ValueError('请先选择产物')
    row = next((r for r in assets.list_assets(limit=500) if r.get('id') == asset_id), None)
    if not row:
        raise ValueError('产物未登记或已删除，请刷新产物库')
    path = assets.absolute(row).resolve(strict=True)
    if not path.is_file() or not path.is_relative_to(assets.ASSETS.resolve()):
        raise ValueError('产物不在铸想产物库内或文件不存在')
    _put_file_on_windows_clipboard(path)
    return f'已复制文件「{path.name}」，可在资源管理器中粘贴。'

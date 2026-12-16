# -*- coding: utf-8 -*-
"""把 boot/ 打成**单文件、双击即装**的 .bat（2026-12-02）。

为什么不用 zip
--------------
用户要求：下载下来双击就开始装，不要再解压一次。
Windows 上最省事、零依赖的做法是「bat + 内嵌 base64 载荷」：
bat 自己把载荷写到 %TEMP%，解压到临时目录，再调用里面的 install.ps1。

产物：`forgeform-setup.bat`（约 20 KB，纯文本，能被浏览器直接下载）

用法：
    python tools/make_setup_bat.py --out forgeform-setup.bat
    python tools/make_setup_bat.py --boot boot --out dist/forgeform-setup.bat

自检：
    set FF_SETUP_EXTRACT_ONLY=1 && forgeform-setup.bat   ← 只解压不安装
"""
from __future__ import annotations

import argparse
import base64
import io
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER = "::FF_PAYLOAD_BELOW::"

HEADER = r"""@echo off
chcp 65001 >nul
title 铸想 ForgeForm 安装
setlocal EnableExtensions
set "FF_TMP=%TEMP%\ForgeFormSetup"
echo.
echo   铸想 ForgeForm · 一键安装
echo   ----------------------------------------
echo   正在准备安装文件（不需要你解压）...

if exist "%FF_TMP%" rd /s /q "%FF_TMP%" >nul 2>&1
if exist "%FF_TMP%" (
  echo   [FAIL] 旧临时目录删不掉：%FF_TMP%
  echo          请先关掉打开了该目录的窗口，或重启后再试。
  set FF_STEP_FAIL=1
  goto :ff_abort
)
mkdir "%FF_TMP%" >nul 2>&1
if not exist "%FF_TMP%" (
  echo   [FAIL] 无法创建临时目录：%FF_TMP%
  set FF_STEP_FAIL=1
  goto :ff_abort
)

set "FF_SELF=%~f0"
set "FF_B64=%FF_TMP%\payload.b64"
set "FF_ZIP=%FF_TMP%\payload.zip"

rem 把自己里面 PAUYLOAD 之后的内容抽出来（base64）
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$p = Get-Content -LiteralPath '%FF_SELF%' -Encoding UTF8; $i = 0;" ^
  "for ($k=0; $k -lt $p.Count; $k++) { if ($p[$k].Trim() -eq '%MARKER%') { $i = $k + 1; break } }" ^
  "if ($i -eq 0) { Write-Error '找不到内嵌载荷'; exit 1 }" ^
  "($p[$i..($p.Count-1)] -join '') | Set-Content -LiteralPath '%FF_B64%' -Encoding ASCII"
if errorlevel 1 goto :fail

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = (Get-Content -LiteralPath '%FF_B64%' -Raw) -replace '\s',''; [IO.File]::WriteAllBytes('%FF_ZIP%', [Convert]::FromBase64String($s))"
if errorlevel 1 goto :fail

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Expand-Archive -LiteralPath '%FF_ZIP%' -DestinationPath '%FF_TMP%\boot' -Force"
if not exist "%FF_TMP%\boot\install.ps1" (
  echo   [FAIL] 安装包解压失败（没找到 install.ps1）
  echo          可能是下载/存储被拦；请把这个窗口截图发给用户。
  set FF_STEP_FAIL=1
  goto :ff_abort
)
if errorlevel 1 goto :fail

if defined FF_SETUP_EXTRACT_ONLY (
  echo   已解压到：%FF_TMP%\boot（仅解压模式，未安装）
  goto :done
)

echo   开始安装...
powershell -NoProfile -ExecutionPolicy Bypass -File "%FF_TMP%\boot\install.ps1"
set "FF_CODE=%ERRORLEVEL%"
if not "%FF_CODE%"=="0" goto :fail

:done
echo.
echo   完成。
pause
endlocal
exit /b 0

:fail
echo.
echo   安装没有完成（上一步有报错）。把这段文字发给用户即可。
pause
endlocal
exit /b 1

"""


def build_payload(boot_dir: Path) -> bytes:
    """把 boot/ 下需要的文件打成一个 zip（内存里）。"""
    keep = ["install.ps1", "install_paths.ps1", "ff_boot.py", "README.txt", "铸想安装.bat"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in keep:
            p = boot_dir / name
            if p.is_file():
                z.write(p, arcname=name)
        z.write(ROOT / 'tools' / 'network_route.py', arcname='network_route.py')
    return buf.getvalue()


def make(boot_dir: Path, out: Path) -> Path:
    data = build_payload(boot_dir)
    b64 = base64.b64encode(data).decode("ascii")
    # 每 120 字符一行，避免单行过长（记事本/older 解析器都安全）
    lines = [b64[i:i + 120] for i in range(0, len(b64), 120)]
    text = HEADER.replace("%MARKER%", MARKER) + MARKER + "\n" + "\n".join(lines) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--boot", default=str(ROOT / "boot"))
    ap.add_argument("--out", default=str(ROOT / "forgeform-setup.bat"))
    ns = ap.parse_args()
    out = make(Path(ns.boot), Path(ns.out))
    size = out.stat().st_size
    print(f"  已生成 {out}（{size/1024:.1f} KB，双击即装，无需解压）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

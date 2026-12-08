#requires -Version 5.1
<#
  ForgeForm launcher - double-click 启动.bat, or run this file directly.

  First run : prepare the desktop runtime and open the Studio window
  Next runs : open the Studio window

  Notes:
    - All logging is ASCII-only on purpose: PS 5.1 reads UTF-8 without BOM as GBK
      and mangles Chinese comments into parser errors.
    - The app keeps running in this window. Close the window to stop it.
#>
param(
    [int]$Port = 7860,
    [switch]$Reinstall,
    # 2026-12-08: 双击启动**不再自动弹出创作空间窗口**（宇凯的要求）。
    #   Defaults to $false: the launcher brings the service up and prints the URL,
    #   and you open the workspace yourself when you actually want to work
    #   (desktop shortcut / "打开创作空间.bat" / the printed link).
    #   Pass -Desktop to get the old behaviour (open the window immediately).
    [switch]$Desktop = $false
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
# Fast path: if an instance is already serving this port, prepare nothing.
# Open the browser and tell the launcher window to close itself.
try {
    # 2026-12-07: identity check. /healthz 200 is not enough -- an old
    # AI-Workshop instance answered on 7860 and we reused it, so the window
    # showed a UI without the ForgeForm sidebar.
    $ident = Invoke-RestMethod ("http://127.0.0.1:{0}/__forgeform_id" -f $Port) -TimeoutSec 2
    $sameRoot = ($ident.kind -eq 'app') -and ($ident.root -and ((Resolve-Path $ident.root -ErrorAction SilentlyContinue).Path -eq (Resolve-Path $root).Path))
    if ($sameRoot) {
        Write-Host ("ForgeForm already running on {0}." -f $Port) -ForegroundColor Green
        # 2026-12-08: only open the workspace when -Desktop was asked for.
        # Double-clicking the launcher is a "make sure it is running" action,
        # not a "start working now" action.
        if ($Desktop) {
            $deskPy = Join-Path $root '.desktop-venv\Scripts\pythonw.exe'
            $winScript = Join-Path $root 'tools\desktop_window.py'
            if ((Test-Path -LiteralPath $deskPy -PathType Leaf) -and (Test-Path -LiteralPath $winScript -PathType Leaf)) {
                Start-Process -FilePath $deskPy -ArgumentList @($winScript, "$Port") -WindowStyle Hidden
            } else {
                Start-Process 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe' ("http://127.0.0.1:{0}/" -f $Port)
            }
            Write-Output "DESKTOP_STARTED"
        } else {
            Write-Output "DESKTOP_SKIPPED"
        }
        Write-Output ("ForgeForm Desktop: http://127.0.0.1:{0}" -f $Port)
        Write-Output ("Open the workspace when you are ready: .\打开创作空间.bat  (or the URL above)")
        exit 0
    }
} catch { }

function Say($msg, $color = 'Cyan') { Write-Host $msg -ForegroundColor $color }
function Btn($msg) { Write-Host $msg -ForegroundColor White -BackgroundColor DarkBlue }

# An already prepared desktop should never wait for network, Python discovery,
# optional dependencies, or an update check before opening the app.
$readyDesktopPy = Join-Path $root '.desktop-venv\Scripts\python.exe'
if ($Desktop -and (Test-Path -LiteralPath $readyDesktopPy -PathType Leaf)) {
    try {
        & $readyDesktopPy -c "import webview" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $env:PYTHONPATH = ''
            $env:PYTHONIOENCODING = 'utf-8'
            $env:PYTHONUTF8 = '1'
            & $readyDesktopPy (Join-Path $root 'tools\studio.py') --port ($Port + 1) --app-port $Port --desktop
            exit $LASTEXITCODE
        }
    } catch { }
}

Say '=========================================='
Say '  ForgeForm  -  one-click launcher'
Say '=========================================='
Say "folder: $root"
Say ''

# ── Self-check before anything else ────────────────────────
# Desktop shortcut + update probe. The probe uses a 4s timeout, so a machine
# without internet still starts in about four seconds instead of hanging.
# Nothing is installed without the user saying yes.
#
# 2026-12-03: the probe used to require `python` on PATH. The bundled installer
# ships its own .venv and does NOT touch PATH, so on those machines the probe was
# skipped silently: logs/bootstrap.json kept the version from the first launch and
# the UI showed an outdated version/update state even after upgrading.
# Resolve an interpreter explicitly (venv first) and say something when we cannot.
$bootstrap = Join-Path $root 'tools\bootstrap.py'
if (Test-Path $bootstrap) {
    $sysPy = $null
    foreach ($cand in @(
        (Join-Path $root '.venv\Scripts\python.exe'),
        (Join-Path $root 'runtime\python\python.exe'))) {
        if (Test-Path $cand) { $sysPy = $cand; break }
    }
    if (-not $sysPy) {
        $onPath = Get-Command python -ErrorAction SilentlyContinue
        if ($onPath) { $sysPy = $onPath.Source }
    }
    if ($sysPy) {
        try {
            $bj = & $sysPy $bootstrap --quiet --no-update 2>$null | Out-String
            if ($bj -match '\{.*\}') {
                $info = $bj.Substring($bj.IndexOf('{')) | ConvertFrom-Json
                $upd = $info.update
                if ($upd.ok -and $upd.newer) {
                    Say ("New version available: " + $upd.latest + "  (current " + $upd.current + ")") 'Yellow'
                    Say "  " + $upd.url
                    Say '  Run 更新.bat to upgrade (keeps config and models).' 'DarkYellow'
                } elseif ($upd.ok) {
                    Say ("Version " + $upd.current + " is up to date.") 'DarkGray'
                } else {
                    Say 'No network, skipping update check.' 'DarkGray'
                }
            }
        } catch {
            Say 'Self-check skipped.' 'DarkGray'
        }
    } else {
        Say 'Self-check skipped: no usable Python yet (first install).' 'DarkGray'
    }
    Say ''
}

# ── 1. python ──────────────────────────────────────────────
# A machine can have Python 3.15 on PATH and nothing else. numpy/pymeshlab have no
# 3.14+ wheels, so pip dies. Strategy: find a supported interpreter anywhere, and if
# there is none, install 3.12.9 for the current user (no admin, no UAC) and keep going.

function Find-SupportedPython {
    # Native launchers write expected lookup failures to stderr. In Windows
    # PowerShell 5.1 Stop would turn those into terminating errors and prevent
    # trying another version or installing Python.
    $ErrorActionPreference = 'Continue'
    # 1) py launcher (most reliable, bypasses PATH order)
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in @('3.12', '3.13', '3.11')) {
            $cand = & py "-$v" -c "import sys;print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $cand) {
                return @{ exe = $cand.Trim(); ver = $v; how = 'py launcher' }
            }
        }
    }
    # 2) well-known install locations (PATH may be stale right after an install)
    $known = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
        'C:\Python312\python.exe'
    )
    foreach ($k in $known) {
        if (Test-Path $k) {
            $v = & $k -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $v) { continue }
            $v = "$v".Trim()
            if ($v -in @('3.11', '3.12', '3.13')) { return @{ exe = $k; ver = $v; how = 'install dir' } }
        }
    }
    # 3) whatever `python` resolves to
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) {
        $v = & $onPath.Source -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
        $v = "$v".Trim()
        if ($v -in @('3.11', '3.12', '3.13')) {
            return @{ exe = $onPath.Source; ver = $v; how = 'PATH' }
        }
    }
    return $null
}

$found = Find-SupportedPython
if (-not $found) {
    Say 'No usable Python found (need 3.11 / 3.12 / 3.13).' 'Yellow'
    Say 'numpy and pymeshlab have no wheels for 3.14+, so those versions cannot be used.' 'DarkGray'
    Say ''
    Btn 'downloading Python 3.12.9 and installing it for the current user'
    Say '  (about 30 MB; installs to %LOCALAPPDATA%\Programs\Python; no admin needed)' 'DarkGray'

    $exe = Join-Path $env:TEMP 'python-3.12.9-amd64.exe'
    $sources = @(
        'https://mirrors.huaweicloud.com/python/3.12.9/python-3.12.9-amd64.exe',
        'https://mirrors.aliyun.com/python-release/windows/python-3.12.9-amd64.exe',
        'https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe'
    )
    $got = $false
    foreach ($src in $sources) {
        try {
            Say "  download: $src"
            $sw = [Diagnostics.Stopwatch]::StartNew()
            Invoke-WebRequest -Uri $src -OutFile $exe -UseBasicParsing -TimeoutSec 300
            $mb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
            if ($mb -lt 10) { throw "file too small ($mb MB)" }
            Say ("  ok {0} MB in {1:N1}s" -f $mb, $sw.Elapsed.TotalSeconds) 'Green'
            $got = $true
            break
        } catch {
            Say ("  failed: {0}" -f $_.Exception.Message) 'DarkYellow'
            if (Test-Path $exe) { Remove-Item $exe -Force -ErrorAction SilentlyContinue }
        }
    }

    if (-not $got) {
        Say 'Download failed. Install Python 3.12 by hand, then run this again:' 'Red'
        Say '  https://www.python.org/downloads/release/python-3129/' 'Yellow'

        exit 1
    }

    Say '  installing (silent, ~1-2 min)...'
    # InstallAllUsers=0 -> per-user, no admin/UAC. Include_launcher=1 so `py -3.12` works.
    Start-Process -FilePath $exe -Wait -ArgumentList `
        '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_test=0', 'Include_launcher=1', 'Include_pip=1'
    Say '  install finished, looking for it again...' 'DarkGray'

    $found = Find-SupportedPython
    if (-not $found) {
        Say 'Still cannot find Python 3.11-3.13 after install.' 'Red'
        Say 'Open a NEW window and run 启动.bat again (PATH needs a refresh).' 'Yellow'

        exit 1
    }
}

$pyExe = $found.exe
$pyVer = $found.ver
Say "python $pyVer  ok  ($pyExe, via $($found.how))" 'Green'

# Open the graphical control center before installing dependencies or models.
$env:PYTHONPATH = ''
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
$studioArgs = @('--port', ($Port + 1), '--app-port', $Port)
if ($Desktop) {
    $desktopRoot = Join-Path $root '.desktop-venv'
    $desktopPy = Join-Path $desktopRoot 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $desktopPy)) {
        & $pyExe -m venv $desktopRoot
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & $desktopPy -c "import importlib.util,sys; sys.exit(any(importlib.util.find_spec(name) is None for name in ('webview','psutil','requests')))"
    if ($LASTEXITCODE -ne 0) {
        Say 'Installing the desktop window runtime...'
        $desktopDeps = Join-Path $root 'requirements-desktop.txt'
        & $desktopPy -m pip install --disable-pip-version-check --timeout 12 --retries 1 -i https://pypi.tuna.tsinghua.edu.cn/simple -r $desktopDeps
        if ($LASTEXITCODE -ne 0) {
            & $desktopPy -m pip install --disable-pip-version-check --timeout 12 --retries 1 -r $desktopDeps
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
    }
    $pyExe = $desktopPy
    $studioArgs += '--desktop'
}
& $pyExe (Join-Path $root 'tools\studio.py') @studioArgs
exit $LASTEXITCODE

param(
    [string]$Dest = '',
    [string]$LocalPkg = '',
    [switch]$NoDeps,
    [switch]$NoDoctor,
    [string]$ShortcutDir = ''
)
# ============================================================
#  铸想 ForgeForm 一键安装（Windows，双击运行）
#  做的事：
#    1. 检查环境（系统 / 显卡 / 磁盘 / 网络）
#    2. 没有 Python 就自动装一个便携版（不碰系统 Python）
#    3. 从 GitHub 拉主包（镜像加速 + 多连接；tar 可边下边解）
#    4. 装运行依赖，跑自检，给出启动方式
#  全程不需要管理员权限，不改系统环境变量。
# ============================================================
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$script:Trace = ($env:FORGEFORM_INSTALL_TRACE -eq '1')
$script:SW = [System.Diagnostics.Stopwatch]::StartNew()
function Trace($msg) {
    if ($script:Trace) { Write-Host ("  [trace +{0:N1}s] {1}" -f $script:SW.Elapsed.TotalSeconds, $msg) -ForegroundColor DarkGray }
}

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $Root 'install_paths.ps1')
$Banner = @'

  ============================================
    铸想 ForgeForm 一键安装
    本地出图 -> 建模 -> 可打印 STL
  ============================================

'@

function Say($msg, $color = 'Gray') { Write-Host $msg -ForegroundColor $color }
function Ok($msg) { Say "  [OK]   $msg" 'Green' }
function Warn($msg) { Say "  [WARN] $msg" 'Yellow' }
function Bad($msg) { Say "  [FAIL] $msg" 'Red' }

function Test-Python($exe) {
    try {
        $v = & $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $v) { return [version]$v }
    } catch { }
    return $null
}

function Find-Python {
    $cands = @()
    foreach ($n in @('python', 'python3', 'py')) {
        $c = Get-Command $n -ErrorAction SilentlyContinue
        if ($c) { $cands += $c.Source }
    }
    foreach ($p in @(
        (Join-Path $Runtime 'python\python.exe'),
        'D:\miniconda3\python.exe',
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe')
    )) { if (Test-Path $p) { $cands += $p } }

    $best = $null
    $bestScore = -1
    foreach ($exe in ($cands | Select-Object -Unique)) {
        $v = Test-Python $exe
        if (-not $v -or $v -lt [version]'3.10') { continue }
        # 打分：hy3dgen=4（建模后端），gradio+torch=2（界面+推理），其它 1
        $score = 1
        try {
            $probe = & $exe -c "import importlib.util as u;print(int(bool(u.find_spec('hy3dgen')))*4 + int(bool(u.find_spec('gradio')) and bool(u.find_spec('torch')))*2)" 2>$null
            if ($probe) { $score = [int]$probe + 1 }
        } catch { }
        if ($score -gt $bestScore) { $bestScore = $score; $best = @{ exe = $exe; ver = "$v"; score = $score } }
    }
    return $best
}

function Get-PythonRuntime {
    Say "  没有可用的 Python（需要 3.10+），自动下载便携版…" 'Yellow'
    $dl = Join-Path $Home2 'python-embed.zip'
    New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
    $urls = @(
        'https://registry.npmmirror.com/-/binary/python/3.12.7/python-3.12.7-embed-amd64.zip',
        'https://mirrors.huaweicloud.com/python/3.12.7/python-3.12.7-embed-amd64.zip',
        'https://www.python.org/ftp/python/3.12.7/python-3.12.7-embed-amd64.zip'
    )
    foreach ($u in $urls) {
        try {
            Say "    取 $($u.Split('/')[2]) …"
            Invoke-WebRequest -Uri $u -OutFile $dl -UseBasicParsing -TimeoutSec 60
            if ((Get-Item $dl).Length -gt 5MB) { break }
        } catch { Warn "    失败：$($_.Exception.Message)" ; $dl = $null }
    }
    if (-not $dl -or -not (Test-Path $dl)) { Bad "Python 便携版下载失败，请检查网络"; exit 1 }
    $pyDir = Join-Path $Runtime 'python'
    if (Test-Path $pyDir) { Remove-Item $pyDir -Recurse -Force }
    Expand-Archive -Path $dl -DestinationPath $pyDir -Force
    # 便携版默认禁用 site-packages 和 pip，这里打开并装 pip
    $pth = Get-ChildItem $pyDir -Filter 'python*._pth' | Select-Object -First 1
    if ($pth) {
        $lines = Get-Content $pth.FullName
        if (-not ($lines -match 'import site')) { Add-Content $pth.FullName 'import site' }
        if (-not ($lines -match 'Lib\\site-packages')) { Add-Content $pth.FullName 'Lib\site-packages' }
    }
    $getpip = Join-Path $Home2 'get-pip.py'
    Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile $getpip -UseBasicParsing -TimeoutSec 60
    & (Join-Path $pyDir 'python.exe') $getpip --no-warn-script-location | Out-Null
    Ok "Python 便携版就绪：$pyDir"
    return (Join-Path $pyDir 'python.exe')
}

function Invoke-Boot([string[]]$bootArgs) {
    # 引擎优先用刚刚找到的 Python；没有就先装便携版
    $py = $script:PyExe
    if (-not $py) { $py = Get-PythonRuntime }
    $engine = Join-Path $Root 'ff_boot.py'
    if (-not (Test-Path $engine)) { $engine = Join-Path $Root 'boot\ff_boot.py' }
    if (-not (Test-Path $engine)) { Bad "安装引擎 ff_boot.py 不在同目录"; exit 1 }
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'
    # 必须 Out-Host：直接输出会被当成函数返回值，退出码就和日志混在一起
    & $py $engine @bootArgs | Out-Host
    return $LASTEXITCODE
}

# ---------------------------------------------------------------- 0. 安装位置
# 默认顺序见 install_paths.ps1：D 盘（≥30 GB）-> 其它非 C 盘（≥30 GB）-> 非 C 盘（≥10 GB）-> C 盘用户目录。
# 选择桌面时统一落到 桌面\ForgeForm；选择盘根时落到 <盘>:\ForgeForm，不散落。

if (-not $Dest) { $Dest = Get-DefaultDest }
$DefaultDest = $Dest

# Interactive installs choose a destination; scripted callers retain -Dest.
if (-not $PSBoundParameters.ContainsKey('Dest') -and [Environment]::UserInteractive) {
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object System.Windows.Forms.FolderBrowserDialog
    # FolderBrowserDialog ignores a non-existent SelectedPath and can silently
    # fall back to Desktop -> files scattered on the desktop. Start from an
    # existing parent instead; Resolve-InstallDest adds the ForgeForm folder.
    $pickerStart = if (Test-Path -LiteralPath $DefaultDest) { $DefaultDest } else { Split-Path -Parent $DefaultDest }
    if (-not (Test-Path -LiteralPath $pickerStart)) { $pickerStart = [System.IO.Path]::GetPathRoot($DefaultDest) }
    Say "  默认安装位置：$DefaultDest（非 C 盘优先；只有 C 盘可用时才装 C 盘）" 'DarkGray'
    $picker.Description = '选择安装文件夹：默认非 C 盘；选“桌面”会自动放进 桌面\ForgeForm 一个文件夹'
    $picker.ShowNewFolderButton = $true
    $picker.SelectedPath = $pickerStart
    if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK -or -not $picker.SelectedPath) {
        Say '已取消安装。' 'Yellow'
        exit 0
    }
    $Dest = $picker.SelectedPath
}
$PickedDest = [System.IO.Path]::GetFullPath($Dest)
$Dest = Resolve-InstallDest $PickedDest
if ($Dest -ne $PickedDest) {
    Say "  已整理到单一安装文件夹：$Dest（不会把程序文件夹散落在桌面/盘根）" 'DarkGray'
}
# Portable Python and installer cache follow the install root (one folder,
# non-C when possible; no %LOCALAPPDATA%\ForgeForm side folder on C).
$Home2 = Join-Path $Dest '.installer'
$Runtime = Join-Path $Home2 'runtime'
$PkgDir = Join-Path $Home2 'pkg'
New-Item -ItemType Directory -Force -Path $Home2 | Out-Null

# ---------------------------------------------------------------- 1. 环境
Say $Banner 'Cyan'
Say '[1/5] 环境检查' 'White'
$os = [System.Environment]::OSVersion.Version
Say "  系统：Windows $($os.Major).$($os.Minor) ($env:PROCESSOR_ARCHITECTURE)"
$gpu = & nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null
if ($gpu) { Ok "显卡：$gpu" } else { Warn "没检测到 NVIDIA 显卡（只能用 CPU 跑，会很慢）" }
$drive = [System.IO.Path]::GetPathRoot($Dest)
$free = [math]::Round((New-Object System.IO.DriveInfo($drive)).AvailableFreeSpace / 1GB, 1)
Say "  磁盘剩余：$free GB（建议 ≥ 30 GB）"
if ($free -lt 10) { Bad "磁盘太小，先清理再装"; exit 1 }

$script:PyExe = $null
$found = Find-Python
if ($found) { $script:PyExe = $found.exe; Ok "Python：$($found.ver)（$($found.exe)）" }
else { Warn "本机没有 3.10+ 的 Python（稍后自动装便携版，不影响系统）" }
if (-not $found) { $script:PyExe = Get-PythonRuntime }
Trace "Find-Python done"

# ---------------------------------------------------------------- 2. 网络
Say ''
Say '[2/5] 网络与加速' 'White'
$mirrorOk = $null
foreach ($m in @('https://gh-proxy.com/', 'https://ghfast.top/')) {
    try {
        $t0 = Get-Date
        $null = Invoke-WebRequest -Uri ($m + 'https://github.com') -Method Head -UseBasicParsing -TimeoutSec 3
        Say "  $($m) 可用（$([math]::Round(((Get-Date)-$t0).TotalMilliseconds)) ms）" 'Green'
        $mirrorOk = $m; break
    } catch { Say "  $($m) 不可用" 'DarkGray' }
}
if (-not $mirrorOk) {
    try { $null = Invoke-WebRequest -Uri 'https://github.com' -Method Head -UseBasicParsing -TimeoutSec 3; $mirrorOk = ''; Ok "GitHub 直连可用" }
    catch { Warn "GitHub 与镜像都不通，仍会尝试下载（可能失败）" }
}
Trace "network probe done"

# ---------------------------------------------------------------- 3. 版本
Say ''
Say '[3/5] 查询最新版本' 'White'
$enginePath = Join-Path $Root 'ff_boot.py'
if (-not (Test-Path $enginePath)) { $enginePath = Join-Path $Root 'boot\ff_boot.py' }
# 2026-12-06：引擎把 traceback 写到 stderr 时，PS 会当成终止性错误把安装打断。
$tag = $null
$ffPrevEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try { $tag = (& $script:PyExe $enginePath tag 2>$null) } catch { $tag = $null }
$ErrorActionPreference = $ffPrevEAP
if ($tag) { $tag = ([string]($tag | Select-Object -First 1)).Trim() }
if (-not $tag) {
    try {
        $api = 'https://api.github.com/repos/TIANKONGskyy/forgeform/releases/latest'
        $rel = Invoke-RestMethod -Uri ($mirrorOk + $api) -UseBasicParsing -TimeoutSec 12 -Headers @{'User-Agent'='ForgeForm-Setup'}
        if ($rel.tag_name) { $tag = $rel.tag_name }
    } catch { }
}
if (-not $tag) { Bad "无法通过 GitHub 或加速源查询最新版本，请检查网络后重试"; exit 1 } else { Ok "最新版本：$tag" }
Trace "tag query done"

# ---------------------------------------------------------------- 4. 下载 + 解压
Say ''
Say '[4/5] 下载并安装（精简主包 · 多源加速）' 'White'
$bootArgs = @('install', '--tag', $tag, '--dest', $Dest)
if ($LocalPkg) { $bootArgs += @('--local', $LocalPkg) }
$code = Invoke-Boot $bootArgs
Say "  （引擎退出码：$code）" 'DarkGray'
if ($code -ne 0) { Bad "下载/解压失败（退出码 $code）"; Read-Host "按回车退出"; exit 1 }
Trace "download/extract done"

# Release zip contains a top-level forgeform-vX.Y.Z folder. Flatten it so
# $Dest\app.py, requirements.txt and tools\ exist where the launcher expects.
$pkgRoot = Get-ChildItem -LiteralPath $Dest -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName 'app.py') } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($pkgRoot -and $pkgRoot.FullName -ne $Dest) {
    Get-ChildItem -LiteralPath $pkgRoot.FullName -Force | Move-Item -Destination $Dest -Force
    Remove-Item -LiteralPath $pkgRoot.FullName -Recurse -Force
    Say "  （已展平发布包目录）" 'DarkGray'
}
Trace "flatten done"

# ---------------------------------------------------------------- 5. 依赖
Say ''
Say '[5/5] 安装运行依赖' 'White'
$req = Join-Path $Dest 'requirements.txt'
if ($NoDeps) { Warn 'skip deps (-NoDeps)' }
elseif (Test-Path $req) {
    $mirrors = @('https://pypi.tuna.tsinghua.edu.cn/simple', 'https://mirrors.aliyun.com/pypi/simple')
    $done = $false
    foreach ($m in $mirrors) {
        Say "  用 $($m.Split('/')[2]) 安装…"
        & $script:PyExe -m pip install -q -r $req -i $m --trusted-host $m.Split('/')[2]
        if ($LASTEXITCODE -eq 0) { $done = $true; break }
    }
    if ($done) { Ok "依赖装好" } else { Warn "依赖安装有问题，稍后可手动跑：python -m pip install -r requirements.txt" }
}

$doctor = Join-Path $Dest 'tools\doctor.py'
if ((Test-Path $doctor) -and (-not $NoDoctor)) { Say ''; Say '  自检：' 'White'; & $script:PyExe $doctor --fix }

# 默认全自主：按硬件选方案，自动补齐星枢 + 出图 + 建模权重
$auto = Join-Path $Dest 'tools\auto_setup.py'
if ($NoDeps) {
    Warn 'skip models (-NoDeps)'
} elseif (Test-Path $auto) {
    Say ''
    Say '  自动装齐（按硬件选方案，星枢 + 出图 + 建模）' 'White'
    & $script:PyExe $auto
    if ($LASTEXITCODE -ne 0) { Warn "自动装齐未完成（退出码 $LASTEXITCODE），重跑安装器可续装" }
}

# ---------------------------------------------------------------- 启动器 + 桌面图标
function New-Shortcut([string]$target, [string]$lnkDir, [string]$name, [string]$workDir) {
    try {
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { return $null }
        if (-not (Test-Path $lnkDir)) { New-Item -ItemType Directory -Force -Path $lnkDir | Out-Null }
        $lnk = Join-Path $lnkDir ($name + '.lnk')
        $ws = New-Object -ComObject WScript.Shell
        $sc = $ws.CreateShortcut($lnk)
        if ($target -like '*.ps1') {
            $sc.TargetPath = (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe')
            $sc.Arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $target + '"'
        } else {
            $sc.TargetPath = $target
        }
        $sc.WorkingDirectory = $workDir
        $icon = Join-Path $workDir 'docs\assets\icon.ico'
        if (Test-Path -LiteralPath $icon -PathType Leaf) {
            $sc.IconLocation = "$icon,0"
        } else {
            $sc.IconLocation = "$env:SystemRoot\System32\shell32.dll,137"
        }
        $sc.Description = '铸想 ForgeForm - 本地出图/建模/可打印 STL'
        $sc.Save()
        return $lnk
    } catch {
        [Console]::Error.WriteLine("创建快捷方式失败: $($_.Exception.Message)")
        return $null
    }
}

try {
    # 2026-12-06：优先指向 GUI 启动器（无黑窗闪过）；没有则回退 .bat
    $gui = Join-Path $Dest 'launch-gui.ps1'
    $launcher = if (Test-Path -LiteralPath $gui) { $gui } else { Join-Path $Dest '启动.bat' }
    $desktop = if ($ShortcutDir) { $ShortcutDir } else { [Environment]::GetFolderPath('Desktop') }
    $startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
    $l1 = New-Shortcut $launcher $desktop '铸想 ForgeForm' $Dest
    $l2 = New-Shortcut $launcher $startMenu '铸想 ForgeForm' $Dest
    if ($l1) { Ok "桌面图标：$l1" } else { Warn "桌面快捷方式创建失败，请从安装目录双击 启动.bat" }
    if ($l2) { Ok "开始菜单：$l2" }
} catch {
    Warn "创建快捷方式失败：$($_.Exception.Message)"
}

Say ''
Say '  安装完成！' 'Green'
Say "  目录：$Dest"
Say '  启动：双击桌面「铸想 ForgeForm」图标（或目录里的 启动.bat）'
Say ''
Say '  下一步（可选）：装出图/建模权重' 'White'
Say "  cd `"$Dest`""
Say '  python tools\first_run.py --with-image'
Say ''
Trace "all done"
Read-Host '按回车关闭'

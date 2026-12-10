# 给「星枢」建一个带星枢图标的快捷方式（不需要管理员权限）。
#
#     powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1
#     powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1 -Desktop
#
# 产物：安装目录下的「星枢 XingShu.lnk」（加 -Desktop 再在桌面放一个）

param([switch]$Desktop)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$script = Join-Path $root "tools\ff_llm.py"
$icon = Join-Path $root "docs\assets\xingshu.ico"
$bat = Join-Path $root "启动-本地对话.bat"

$targets = @(Join-Path $root "星枢 XingShu.lnk")
if ($Desktop) { $targets += Join-Path ([Environment]::GetFolderPath("Desktop")) "星枢 XingShu.lnk" }

$sh = New-Object -ComObject WScript.Shell
foreach ($lnk in $targets) {
    $s = $sh.CreateShortcut($lnk)
    if (Test-Path $bat) {
        $s.TargetPath = $bat
    } else {
        $s.TargetPath = $py
        $s.Arguments = "`"$script`""
    }
    $s.WorkingDirectory = $root
    if (Test-Path $icon) { $s.IconLocation = "$icon,0" }
    $s.Description = "星枢 XingShu · 铸想本地对话服务（llama.cpp 内核，:8090）"
    $s.WindowStyle = 1
    $s.Save()
    Write-Host "已创建：$lnk" -ForegroundColor Green
}

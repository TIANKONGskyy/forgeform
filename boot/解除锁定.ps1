# 取消下载文件的“来自 Internet”标记（MOTW）
# 用法：右键 → 使用 PowerShell 运行；或 powershell -File 解除锁定.ps1
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Get-ChildItem -LiteralPath $dir -Recurse -File -Include *.bat,*.cmd,*.ps1,*.exe,*.msi,*.dll |
  ForEach-Object {
    try {
      Unblock-File -LiteralPath $_.FullName -ErrorAction Stop
      Write-Host ("unblocked " + $_.Name) -ForegroundColor Green
    } catch { Write-Host ("skip " + $_.Name) -ForegroundColor DarkGray }
  }
Write-Host ""
Write-Host "完成。如果仍被智能应用控制拦住，说明系统开着 SAC：" -ForegroundColor Yellow
Write-Host "设置 → 隐私和安全性 → Windows 安全中心 → 应用和浏览器控制 → 智能应用控制 → 关闭" -ForegroundColor Yellow
Write-Host "（SAC 只拦截「未签名 + 来自网络」的程序；关后双击安装器即可安装）" -ForegroundColor DarkGray
Read-Host "按回车退出"

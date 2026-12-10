# 铸想 ForgeForm · 给自建对话服务装 GPU 内核（llama.cpp Vulkan 版）
#
# 为什么需要这个脚本：本机（以及不少家宽）DNS 会把 github.com 解析成 127.0.0.1，
# 直接 curl / winget / 浏览器下载都会失败。这里用阿里 DNS 查出真实 IP，
# 再用 curl --resolve 钉住，就能正常下载（实测 ~200 KB/s）。
#
# 用法（在铸想安装目录下）：
#     powershell -ExecutionPolicy Bypass -File tools\install_llama_gpu.ps1
#     powershell -ExecutionPolicy Bypass -File tools\install_llama_gpu.ps1 -Version b13120
#
# 装完不需要改任何代码：ff_llm.py 会自动优先使用 runtime\llama-vulkan\llama-server.exe。

param(
    [string]$Version = "b13095",
    [string]$Variant = "vulkan",     # vulkan | cpu | cuda（cuda 官方只发部分版本）
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = Split-Path -Parent $PSScriptRoot
$dst = Join-Path $root "runtime\llama-$Variant"
$zip = Join-Path $env:TEMP "llama-$Variant-$Version.zip"
$url = "https://github.com/ggml-org/llama.cpp/releases/download/$Version/llama-$Version-bin-win-$Variant-x64.zip"

if ((Test-Path (Join-Path $dst "llama-server.exe")) -and -not $Force) {
    Write-Host "已存在：$dst\llama-server.exe（要重装请加 -Force）" -ForegroundColor Yellow
} else {
    # 1) 查真实 IP（系统 DNS 可能把 github.com 指到 127.0.0.1）
    $ip = $null
    foreach ($dns in @("223.5.5.5", "119.29.29.29", "8.8.8.8")) {
        try {
            $ip = (Resolve-DnsName github.com -Type A -Server $dns -ErrorAction Stop |
                   Where-Object { $_.IPAddress } | Select-Object -First 1 -ExpandProperty IPAddress)
            if ($ip -and $ip -notlike "127.*") { Write-Host "github.com -> $ip（来自 $dns）" ; break }
        } catch { }
    }
    if (-not $ip -or $ip -like "127.*") { $ip = "20.247.166.64"; Write-Host "用默认 IP $ip" }

    Write-Host "下载 $url"
    Write-Host "保存到 $zip（断了重跑本脚本会断点续传）"
    & curl.exe -sSL -C - --resolve "github.com:443:$ip" --max-time 1800 `
        --retry 8 --retry-delay 3 --retry-all-errors -o $zip $url
    if ($LASTEXITCODE -ne 0) { throw "下载失败（curl 退出码 $LASTEXITCODE）" }

    $size = (Get-Item $zip).Length
    if ($size -lt 10MB) { throw "文件太小（$([math]::Round($size/1MB,1)) MB），多半没下完，重跑一次续传" }
    Write-Host ("下载完成：{0:N1} MB" -f ($size / 1MB))

    # 2) 解压（整包都要：llama-server-impl.dll / ggml-$Variant.dll / llama.dll 缺一不可）
    $tmp = Join-Path $env:TEMP "llama-$Variant-x"
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    Copy-Item (Join-Path $tmp "*") -Destination $dst -Recurse -Force
    Write-Host "已安装到 $dst" -ForegroundColor Green
}

# 3) 自检：能列出设备说明后端正常（这一步最容易暴露"核显抢跑"）
#    注意：llama.cpp 把版本/设备信息写到 stderr，PowerShell 直接调用会产生
#    NativeCommandError（脚本被判失败）。这里统一走 cmd /c 重定向，拿纯文本。
$exe = Join-Path $dst "llama-server.exe"
if (Test-Path $exe) {
    $ver = cmd /c "`"$exe`" --version 2>&1"
    $ver | Where-Object { $_ -match "version" } | Select-Object -First 1
    $cli = Join-Path $dst "llama-cli.exe"
    if (Test-Path $cli) {
        Write-Host "`n可用设备：" -ForegroundColor Cyan
        (cmd /c "`"$cli`" --list-devices 2>&1") | Select-Object -First 10
        Write-Host "`n提示：ff_llm.py 会自动挑 NVIDIA/AMD 那块；要指定核显用 set FF_LLM_DEVICE=Vulkan0"
    }
}
exit 0

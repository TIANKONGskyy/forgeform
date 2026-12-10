param(
    [string]$Version = "b13095",
    [string]$Variant = "auto",     # auto | vulkan | cuda | cpu
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = Split-Path -Parent $PSScriptRoot

# Auto: NVIDIA -> CUDA 12.4, others -> Vulkan.
# V100/Volta has no Vulkan device; installing vulkan then fails --list-devices.
if ($Variant -eq "auto") {
    $hasNvidia = $null -ne (Get-Command nvidia-smi -ErrorAction SilentlyContinue)
    $Variant = if ($hasNvidia) { "cuda" } else { "vulkan" }
}
$assetVariant = if ($Variant -like "cuda*") { "cuda-12.4" } else { $Variant }
$dstName = if ($Variant -like "cuda*") { "llama-cuda" } else { "llama-$Variant" }
$dst = Join-Path $root "runtime\$dstName"
$zip = Join-Path $env:TEMP "llama-$assetVariant-$Version.zip"
$asset = "llama-$Version-bin-win-$assetVariant-x64.zip"
$github = "https://github.com/ggml-org/llama.cpp/releases/download/$Version/$asset"

if ((Test-Path (Join-Path $dst "llama-server.exe")) -and -not $Force) {
    Write-Host "Already installed: $dst\llama-server.exe (use -Force to reinstall)" -ForegroundColor Yellow
} else {
    Write-Host "Downloading $asset ($Variant)"
    $urls = @("https://gh-proxy.com/$github", "https://ghfast.top/$github", $github)
    $ok = $false
    foreach ($u in $urls) {
        Write-Host "  trying $u"
        & curl.exe -sSL --ssl-no-revoke -C - --max-time 3600 --retry 5 --retry-delay 3 -o $zip $u
        if ($LASTEXITCODE -eq 0 -and (Test-Path $zip) -and (Get-Item $zip).Length -gt 10MB) {
            $ok = $true
            break
        }
    }
    if (-not $ok) { throw "Download failed: $zip" }
    Write-Host ("Downloaded: {0:N1} MB" -f ((Get-Item $zip).Length / 1MB))

    $tmp = Join-Path $env:TEMP "llama-$assetVariant-x"
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    Copy-Item (Join-Path $tmp "*") -Destination $dst -Recurse -Force
    Write-Host "Installed to $dst" -ForegroundColor Green
}

$exe = Join-Path $dst "llama-server.exe"
if (Test-Path $exe) {
    $ver = cmd /c "`"$exe`" --version 2>&1"
    $ver | Where-Object { $_ -match "version" } | Select-Object -First 1
    $cli = Join-Path $dst "llama-cli.exe"
    if (Test-Path $cli) {
        Write-Host "Available devices:"
        (cmd /c "`"$cli`" --list-devices 2>&1") | Select-Object -First 10
    }
}
exit 0

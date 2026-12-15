#requires -Version 5.1
<#
  ForgeForm updater.

  Downloads the latest release zip, extracts it to a temp dir, and merges the
  new source over the current install. User data is preserved:
    config.json / outputs / models / .venv / logs / projects / temp

  ASCII-only on purpose: PS 5.1 reads UTF-8 without BOM as GBK and mangles
  Chinese comments into parser errors.
#>
param(
    [string]$Repo = 'zyktspace/forgeform',
    [string]$ManifestUrl = 'https://zykt.space/downloads/forgeform-latest.json',
    [string]$Version = 'latest',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Say($msg, $color = 'Cyan') { Write-Host $msg -ForegroundColor $color }

Say '=========================================='
Say '  ForgeForm  -  updater'
Say '=========================================='

# ── current version ────────────────────────────────────────
$localVer = 'unknown'
$vf = Join-Path $root 'VERSION'
if (Test-Path $vf) { $localVer = (Get-Content $vf -Raw).Trim() }
Say "current version: $localVer"
Say "install dir:     $root"
Say ''

# ── download ───────────────────────────────────────────────
$sources = @()
if ($Version -eq 'latest') {
    # Prefer the site manifest: it carries the current tag, byte size, SHA256
    # and the Gitee mirror. GitHub latest is stale (v4.6.22) and must not be
    # used as the default update source.
    $manifest = Invoke-RestMethod -Uri $ManifestUrl -UseBasicParsing -TimeoutSec 30
    $tag = [string]$manifest.tag
    if ($tag -notmatch '^v\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.-]+)?$') { throw 'Invalid manifest tag' }
    $zipName = "forgeform-$tag.zip"
    $info = $manifest.assets.PSObject.Properties[$zipName].Value
    if (-not $info) { throw "Manifest has no $zipName asset" }
    $asset = [pscustomobject]@{
        size = [int64]$info.bytes
        digest = "sha256:$($info.sha256)"
    }
    if ($info.url) { $sources += "https://zykt.space$($info.url)" }
    if ($manifest.mirrors -and $manifest.mirrors.gitee) { $sources += [string]$manifest.mirrors.gitee }
} else {
    $api = "https://gitee.com/api/v5/repos/$Repo/releases/tags/$([uri]::EscapeDataString($Version))"
    $rel = Invoke-RestMethod -Uri $api -UseBasicParsing -TimeoutSec 30
    $tag = $rel.tag_name
    $zipName = "forgeform-$tag.zip"
    $asset = @($rel.assets | Where-Object { $_.name -eq $zipName })
    if ($asset.Count -ne 1) { throw "Release has no unique $zipName asset" }
    $asset = $asset[0]
    if ($asset.browser_download_url) { $sources += [string]$asset.browser_download_url }
    $sources += "https://zykt.space/downloads/$zipName"
}
if ($tag -notmatch '^v\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.-]+)?$') { throw 'Invalid release tag' }
if ($sources.Count -eq 0) { throw 'No update source available' }
Say "target release: $tag"

$tmp = Join-Path $env:TEMP ('forgeform-update-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
if (-not [IO.Path]::GetFullPath($tmp).StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid temporary path' }
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$zip = Join-Path $tmp $zipName
$got = $false
foreach ($src in $sources) {
    try {
        Say "download: $src"
        $sw = [Diagnostics.Stopwatch]::StartNew()
        Invoke-WebRequest -Uri $src -OutFile $zip -UseBasicParsing -TimeoutSec 180
        $mb = [math]::Round((Get-Item $zip).Length / 1MB, 2)
        if ($asset.size -and (Get-Item $zip).Length -ne $asset.size) { throw 'Asset size mismatch' }
        if ($asset.digest -match '^sha256:(.+)$') {
            if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $Matches[1]) { throw 'Asset checksum mismatch' }
        }
        Say ("  ok  {0} MB in {1:N1}s" -f $mb, $sw.Elapsed.TotalSeconds) 'Green'
        $got = $true
        break
    } catch {
        Say ("  failed: {0}" -f $_.Exception.Message) 'DarkYellow'
        if (Test-Path $zip) { Remove-Item $zip -Force -ErrorAction SilentlyContinue }
    }
}
if (-not $got) {
    Say 'All sources failed. Check network / proxy, then retry.' 'Red'
    exit 1
}

# ── extract ────────────────────────────────────────────────
Say ''
Say 'extracting...'
Expand-Archive -Path $zip -DestinationPath $tmp -Force
$newRoot = Get-ChildItem $tmp -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'app.py') } | Select-Object -First 1
if (-not $newRoot) {
    Say 'extracted archive has no app.py; abort.' 'Red'
    exit 1
}
$newVer = 'unknown'
$nvf = Join-Path $newRoot.FullName 'VERSION'
if (Test-Path $nvf) { $newVer = (Get-Content $nvf -Raw).Trim() }
Say "package version: $newVer"
if ($newVer -ne $tag.Substring(1)) { throw 'Package version does not match requested release' }

if ($newVer -ne 'unknown' -and $newVer -eq $localVer) {
    Say ''
    Say "already on $localVer - nothing to do." 'Green'
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Read-Host 'Press Enter to close'
    exit 0
}
if ($newVer -match '^\d+\.\d+\.\d+$' -and $localVer -match '^\d+\.\d+\.\d+$') {
    if ([version]$newVer -lt [version]$localVer) {
        Say ''
        Say "refusing downgrade: package $newVer is older than local $localVer." 'Red'
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        Read-Host 'Press Enter to close'
        exit 1
    }
}

# ── merge via updater.py ───────────────────────────────────
Say ''
Say 'merging new files (user data is kept)...'
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

$args = @((Join-Path $root 'tools\updater.py'), '--from', $newRoot.FullName, '--to', $root)
if ($DryRun) { $args += '--dry-run' }
& $py @args
if ($LASTEXITCODE -ne 0) {
    Say 'merge failed.' 'Red'
    Read-Host 'Press Enter to close'
    exit 1
}

if ($DryRun) {
    Say ''
    Say '(dry run - nothing written)' 'Yellow'
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Read-Host 'Press Enter to close'
    exit 0
}

# ── deps may have changed ──────────────────────────────────
$req = Join-Path $root 'requirements.txt'
$stamp = Join-Path $root '.venv\.deps-ok'
if ((Test-Path $py) -and (Test-Path $req)) {
    if (-not (Test-Path $stamp) -or (Get-Item $req).LastWriteTime -gt (Get-Item $stamp).LastWriteTime) {
        Say ''
        Say 'requirements changed - installing...'
        & $py -m pip install -r $req -q
        if ($LASTEXITCODE -eq 0) { New-Item -ItemType File -Path $stamp -Force | Out-Null }
        else { Say 'pip failed; run 启动.bat again to retry.' 'Yellow' }
    }
}

Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

Say ''
Say '=== updated ===' 'Green'
Say "  $localVer -> $newVer"
Say ''
Say 'next:'
Say '  double-click 启动.bat'
Read-Host 'Press Enter to close'

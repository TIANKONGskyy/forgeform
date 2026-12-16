# Installer path rules (ASCII only, safe on Windows PowerShell 5.1).
# Default destination: non-C fixed drive with enough free space (D: preferred),
# never the Desktop and never a drive root. Choosing Desktop installs into
# Desktop\ForgeForm, so only ONE folder appears on the desktop.

function Get-InstallDrives {
    $out = @()
    try {
        $drives = Get-PSDrive -PSProvider FileSystem -ErrorAction Stop
        foreach ($d in $drives) {
            if ($d.Root -notmatch '^[A-Za-z]:\\$') { continue }
            if ($null -eq $d.Free) { continue }
            $kind = 'Unknown'
            try {
                $kind = ([System.IO.DriveInfo]::new($d.Root)).DriveType.ToString()
            } catch { }
            $out += [pscustomobject]@{
                Name = $d.Name
                Root = $d.Root
                Free = [double]$d.Free
                Type = $kind
            }
        }
    } catch { }
    return $out
}

function Get-DefaultDest {
    param([object[]]$Drives = $null)
    if ($null -eq $Drives) { $Drives = @(Get-InstallDrives) }
    # Only local fixed / removable drives. Skip CD-ROM and network shares.
    $usable = @($Drives | Where-Object {
        $_ -and $_.Free -gt 0 -and $_.Root -match '^[A-Za-z]:\\$' -and
        ($_.Type -notin @('CDRom', 'Network'))
    })
    # 1) D: with enough room for app + models is the preferred default.
    $d = $usable | Where-Object { $_.Name -ieq 'D' -and $_.Free -ge 30GB } | Select-Object -First 1
    if ($d) { return ([System.IO.Path]::Combine($d.Root, 'ForgeForm')) }
    # 2) any other non-C drive with >= 30GB (largest free).
    $nonc = $usable | Where-Object { $_.Name -ine 'C' -and $_.Free -ge 30GB } |
        Sort-Object Free -Descending | Select-Object -First 1
    if (-not $nonc) {
        # 3) non-C drive with >= 10GB is still better than filling C.
        $nonc = $usable | Where-Object { $_.Name -ine 'C' -and $_.Free -ge 10GB } |
            Sort-Object Free -Descending | Select-Object -First 1
    }
    if ($nonc) { return ([System.IO.Path]::Combine($nonc.Root, 'ForgeForm')) }
    # 4) only C has usable space: install under the user profile, not Desktop.
    return ([System.IO.Path]::Combine($env:USERPROFILE, 'ForgeForm'))
}

function Resolve-InstallDest {
    param(
        [string]$Path,
        [string]$Desktop = '',
        [string]$UserHome = ''
    )
    if (-not $Path) { return $Path }
    $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\')
    # Drive root (D:\) -> D:\ForgeForm (never scatter into drive root).
    if ($full -match '^[A-Za-z]:$') {
        return ([System.IO.Path]::Combine($full + '\', 'ForgeForm'))
    }
    if (-not $Desktop) { $Desktop = [Environment]::GetFolderPath('Desktop') }
    if (-not $UserHome) { $UserHome = [Environment]::GetFolderPath('UserProfile') }
    # Desktop -> Desktop\ForgeForm (one folder, everything inside it).
    if ($Desktop -and ($full -ieq ([System.IO.Path]::GetFullPath($Desktop).TrimEnd('\')))) {
        return ([System.IO.Path]::Combine($full, 'ForgeForm'))
    }
    # User profile root -> <profile>\ForgeForm.
    if ($UserHome -and ($full -ieq ([System.IO.Path]::GetFullPath($UserHome).TrimEnd('\')))) {
        return ([System.IO.Path]::Combine($full, 'ForgeForm'))
    }
    return $full
}

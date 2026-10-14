# Installs updates or removes the htpc suite and its tray app for the current Windows user
# Nothing is switched on unless a flag asks for it since every part is opt in
[CmdletBinding()]
param(
    [switch]$List,
    [string[]]$Enable = @(),
    [string[]]$Disable = @(),
    [switch]$All,
    [string]$RomShare = '',
    [string]$SgdbKey = '',
    [string]$KioskZip = '',
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$Enable = ($Enable | Where-Object { $_ }) -join ','
$Disable = ($Disable | Where-Object { $_ }) -join ','
$Repo = Split-Path -Parent $PSScriptRoot
$Share = Join-Path $env:LOCALAPPDATA 'htpc-suite'
$Files = Join-Path $Share 'files'
$Bin = Join-Path $Share 'bin'
$Py = Join-Path $Share 'venv\Scripts\python.exe'
$PyW = Join-Path $Share 'venv\Scripts\pythonw.exe'
$App = Join-Path $Share 'htpc_suite.py'
$StartMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'HTPC Suite.lnk'
$Startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'HTPC Suite.lnk'
$KioskRepo = 'jsphgei-dot/youtube-tv-kiosk'
$KioskAsset = 'youtube-tv-kiosk-windows.zip'
$SuitePy = 'htpc_suite.py', 'suite_common.py', 'suite_core.py', 'suite_gui.py', 'rom_links.py', 'steam_games.py', 'vdf.py'
$script:Failed = $false

function Say([string]$Text) { Write-Host "==> $Text" }

function Invoke-Suite {
    & $Py $App @args
    if ($LASTEXITCODE -ne 0) { $script:Failed = $true }
}

# Returns a python 3.11 or newer and installs one from winget when there is none
function Get-BasePython {
    $check = 'import sys; print(sys.executable if sys.version_info >= (3, 11) else "")'
    foreach ($name in 'py', 'python') {
        if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { continue }
        $exe = if ($name -eq 'py') { & py -3 -c $check 2>$null } else { & python -c $check 2>$null }
        if ($LASTEXITCODE -eq 0 -and $exe) { return "$exe".Trim() }
    }
    Say 'Installing Python 3.13 for this user'
    winget install --id Python.Python.3.13 -e --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Null
    $exe = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
    if (-not (Test-Path -LiteralPath $exe)) { throw 'Python could not be installed. Install Python 3.11 or newer and run this again.' }
    return $exe
}

function New-Shortcut([string]$Path, [string]$Arguments) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $PyW
    $link.Arguments = "`"$App`" $Arguments".Trim()
    $link.WorkingDirectory = $Share
    $link.IconLocation = "$env:SystemRoot\System32\joy.cpl,0"
    $link.Save()
}

function Stop-TrayApp {
    $procs = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*htpc_suite.py*' })
    foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    return $procs.Count -gt 0
}

function Copy-Fresh([string]$From, [string]$To) {
    if (Test-Path -LiteralPath $To) { Remove-Item -LiteralPath $To -Recurse -Force }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $To) | Out-Null
    Copy-Item -LiteralPath $From -Destination $To -Recurse -Force
}

# Stages the kiosk from -KioskZip or the latest release and keeps the last copy when neither works
function Save-Kiosk {
    $zip = Join-Path $env:TEMP 'htpc-suite-kiosk.zip'
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    if ($KioskZip) {
        Copy-Item -LiteralPath $KioskZip -Destination $zip
    } elseif (Get-Command gh -ErrorAction SilentlyContinue) {
        gh release download --repo $KioskRepo --pattern $KioskAsset --output $zip 2>$null | Out-Null
    }
    if (-not (Test-Path -LiteralPath $zip)) {
        try { Invoke-WebRequest "https://github.com/$KioskRepo/releases/latest/download/$KioskAsset" -OutFile $zip -UseBasicParsing } catch { }
    }
    if (-not (Test-Path -LiteralPath $zip)) {
        Write-Warning 'Could not get the YouTube TV kiosk release (log in with gh auth login or pass -KioskZip FILE)'
        return
    }
    $unpacked = Join-Path $env:TEMP 'htpc-suite-kiosk'
    Remove-Item -LiteralPath $unpacked -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -LiteralPath $zip -DestinationPath $unpacked
    $exe = Get-ChildItem -LiteralPath $unpacked -Recurse -Filter 'youtube-tv-kiosk.exe' | Select-Object -First 1
    if ($exe) { Copy-Fresh $exe.DirectoryName (Join-Path $Files 'youtube-tv-kiosk\youtube-tv-kiosk') }
    else { Write-Warning 'The kiosk release has no youtube-tv-kiosk.exe' }
    Remove-Item -LiteralPath $zip, $unpacked -Recurse -Force -ErrorAction SilentlyContinue
}

function Add-UserPath {
    $path = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (($path -split ';') -notcontains $Bin) {
        [Environment]::SetEnvironmentVariable('Path', (@($path, $Bin) | Where-Object { $_ }) -join ';', 'User')
        New-Item -ItemType File -Force -Path (Join-Path $Share 'path-added') | Out-Null
    }
}

function Remove-UserPath {
    if (-not (Test-Path -LiteralPath (Join-Path $Share 'path-added'))) { return }
    $path = [Environment]::GetEnvironmentVariable('Path', 'User')
    [Environment]::SetEnvironmentVariable('Path', (($path -split ';') | Where-Object { $_ -and $_ -ne $Bin }) -join ';', 'User')
}

function Enable-RomShare {
    $spec = $RomShare -replace '/', '\'
    if ($spec -notmatch '^\\\\([^\\]+)\\([^\\]+)$') { throw '-RomShare wants \\SERVER\SHARE' }
    $details = [ordered]@{ server = $Matches[1]; share = $Matches[2] }
    $details.username = Read-Host "User name for $spec"
    $secure = Read-Host 'Password' -AsSecureString
    $details.password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    Say 'Switching on the shared ROM folder'
    $details | ConvertTo-Json -Compress | & $Py $App --enable rom-share --params-stdin
    if ($LASTEXITCODE -ne 0) { $script:Failed = $true }
}

function Install-Suite {
    $first = -not (Test-Path -LiteralPath (Join-Path $Share '.installed'))
    Say ($(if ($first) { 'Installing the htpc suite' } else { 'Updating the htpc suite' }))
    New-Item -ItemType Directory -Force -Path $Share, $Files, $Bin | Out-Null

    if (-not (Test-Path -LiteralPath $Py)) {
        $base = Get-BasePython
        Say 'Making the suite its own Python environment'
        & $base -m venv (Join-Path $Share 'venv')
    }
    & $Py -c 'import PySide6' 2>$null
    if ($LASTEXITCODE -ne 0) {
        Say 'Installing PySide6 for the tray app'
        & $Py -m pip install --quiet PySide6
        if ($LASTEXITCODE -ne 0) { throw 'PySide6 could not be installed' }
    }

    Say 'Staging the opt in parts'
    foreach ($f in $SuitePy) { Copy-Item -LiteralPath (Join-Path $Repo "shared\suite\$f") -Destination $Share -Force }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'suite\htpc-suite-helper.ps1') -Destination $Share -Force
    New-Item -ItemType Directory -Force -Path (Join-Path $Files 'config'), (Join-Path $Files 'l3r3-quit'), (Join-Path $Files 'controller-wake') | Out-Null
    foreach ($f in 'rom-links.toml', 'steam-games.toml') {
        Copy-Item -LiteralPath (Join-Path $Repo "shared\suite\$f") -Destination (Join-Path $Files 'config') -Force
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'install-l3r3-quit.ps1') -Destination (Join-Path $Files 'l3r3-quit') -Force
    Copy-Fresh (Join-Path $PSScriptRoot 'l3r3-quit') (Join-Path $Files 'l3r3-quit\l3r3-quit')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'enable-controller-wake.ps1') -Destination (Join-Path $Files 'controller-wake') -Force
    Save-Kiosk

    Say 'Installing the HTPC Suite tray app and commands'
    $commands = @{ 'htpc-suite' = 'htpc_suite.py'; 'htpc-rom-links' = 'rom_links.py'; 'htpc-steam-games' = 'steam_games.py' }
    foreach ($name in $commands.Keys) {
        Set-Content -LiteralPath (Join-Path $Bin "$name.cmd") -Value "@`"$Py`" `"$(Join-Path $Share $commands[$name])`" %*" -Encoding ASCII
    }
    Add-UserPath
    New-Shortcut $StartMenu ''
    New-Shortcut $Startup '--hidden'

    Say 'Refreshing the parts that are switched on'
    Invoke-Suite --refresh-files
    Set-Content -LiteralPath (Join-Path $Share '.installed') -Value 'installed'

    if ($SgdbKey) {
        $SgdbKey | & $Py $App --save-sgdb-key
        Say 'Saved the SteamGridDB API key'
    }
    if ($RomShare) { Enable-RomShare }
    if ($All) {
        Say 'Switching on every part'
        Invoke-Suite --all
    } elseif ($Enable) {
        Say "Switching on $Enable"
        Invoke-Suite --enable $Enable
    }
    if ($Disable) {
        Say "Switching off $Disable"
        Invoke-Suite --disable $Disable
    }

    if (Stop-TrayApp) { Say 'Restarting the running tray app' }
    Start-Process -FilePath $PyW -ArgumentList "`"$App`" --hidden" -WorkingDirectory $Share
    if ($script:Failed) {
        Write-Warning 'Some parts could not be changed, see above'
        exit 1
    } elseif ($first -and -not ($Enable -or $All -or $RomShare)) {
        Say 'Done. Everything starts off, so open HTPC Suite from the Start menu or run this with -List to pick what to switch on'
    } else {
        Say 'Done. Your on and off choices were kept'
    }
}

function Uninstall-Suite {
    Say 'Stopping the tray app'
    Stop-TrayApp | Out-Null
    if (Test-Path -LiteralPath $Py) {
        Say 'Putting back everything the suite changed'
        Invoke-Suite --reset
        if ($script:Failed) { Write-Warning 'Some parts could not be put back, see above' }
    }
    Remove-Item -LiteralPath $StartMenu, $Startup -Force -ErrorAction SilentlyContinue
    Remove-UserPath
    Remove-Item -LiteralPath $Share -Recurse -Force -ErrorAction SilentlyContinue
    Say 'Done. Programs you had before the suite were left installed'
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this from a normal PowerShell. It asks for administrator rights only for the parts that need them.'
}
if ($Uninstall) {
    Uninstall-Suite
} elseif ($List) {
    if (-not (Test-Path -LiteralPath $Py)) { throw 'The suite is not installed yet so run this without -List first' }
    & $Py $App --list
} else {
    Install-Suite
}

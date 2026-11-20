# Installs updates or removes the htpc suite and its tray app for the current Windows user
# Nothing is switched on unless a flag asks for it since every part is opt in
# Parts that are already on but out of date are updated unless -NoUpdate is passed
# -FromTray is the tray app's Update now, which tells the tray how it went and never leaves it stopped
[CmdletBinding()]
param(
    [switch]$List,
    [string[]]$Enable = @(),
    [string[]]$Disable = @(),
    [switch]$All,
    [string]$RomShare = '',
    [string]$SgdbKey = '',
    [string]$KioskZip = '',
    [switch]$NoUpdate,
    [switch]$FromTray,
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
$SuitePy = 'htpc_suite.py', 'suite_common.py', 'suite_core.py', 'suite_gui.py', 'rom_links.py', 'steam_games.py', 'vdf.py',
    'emulator_settings.py', 'screens.py', 'play.py', 'text_vdf.py', 'save_sync.py', 'ps2_cards.py', 'rom_stream.py', 'mfusepy.py', 'settings_merge.py', 'rom_keep.py', 'restart.py',
    'steam_input_check.py', 'steam_update.py'
$script:Failed = $false

function Say([string]$Text) { Write-Host "==> $Text" }

function Invoke-Suite {
    & $Py $App @args
    if ($LASTEXITCODE -ne 0) { $script:Failed = $true }
}

# Runs a probe whose errors only mean no, since Windows PowerShell turns any stderr line into a stop under Stop
function Invoke-Probe([string]$Exe, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    try { $out = & $Exe @Arguments 2>$null } catch { return $null }
    if ($LASTEXITCODE -ne 0) { return $null }
    return "$out".Trim()
}

# Returns a python 3.11 or newer and installs one from winget when there is none
# The Microsoft Store python.exe alias only prints where to get Python and fails, so it never counts
function Get-BasePython {
    # No double quotes in the code since Windows PowerShell drops them on the way to python
    $check = 'import sys; print(sys.executable if sys.version_info >= (3, 11) else str())'
    foreach ($name in 'py', 'python') {
        if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { continue }
        $exe = if ($name -eq 'py') { Invoke-Probe py '-3', '-c', $check } else { Invoke-Probe python '-c', $check }
        if ($exe) { return $exe }
    }
    Say 'Installing Python 3.13 for this user'
    $out = winget install --id Python.Python.3.13 -e --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity
    $exe = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        $out | Where-Object { "$_".Trim() -match '\w{3}' } | Select-Object -Last 3 | ForEach-Object { Write-Host "    $_" }
        throw 'Python could not be installed. Install Python 3.11 or newer and run this again.'
    }
    return $exe
}

# Writes System.AppUserModel.ID into a shortcut, which WScript.Shell cannot do
$ShortcutId = @'
using System;
using System.Runtime.InteropServices;
public static class HtpcShortcutId {
    [StructLayout(LayoutKind.Sequential)] struct PropertyKey { public Guid Format; public uint Id; }
    [StructLayout(LayoutKind.Sequential)] struct PropVariant { public ushort Type; ushort R1, R2, R3; public IntPtr Value; IntPtr Value2; }
    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore {
        [PreserveSig] int GetCount(out uint count);
        [PreserveSig] int GetAt(uint index, out PropertyKey key);
        [PreserveSig] int GetValue(ref PropertyKey key, out PropVariant value);
        [PreserveSig] int SetValue(ref PropertyKey key, ref PropVariant value);
        [PreserveSig] int Commit();
    }
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SHGetPropertyStoreFromParsingName(string path, IntPtr bind, int flags, ref Guid iid, out IPropertyStore store);
    [DllImport("ole32.dll")] static extern int PropVariantClear(ref PropVariant value);
    public static void Set(string path, string appId) {
        Guid iid = typeof(IPropertyStore).GUID;
        IPropertyStore store;
        Marshal.ThrowExceptionForHR(SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 2, ref iid, out store));
        try {
            PropertyKey key = new PropertyKey { Format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Id = 5 };
            PropVariant value = new PropVariant { Type = 31, Value = Marshal.StringToCoTaskMemUni(appId) };
            try {
                Marshal.ThrowExceptionForHR(store.SetValue(ref key, ref value));
                Marshal.ThrowExceptionForHR(store.Commit());
            } finally { PropVariantClear(ref value); }
        } finally { Marshal.ReleaseComObject(store); }
    }
}
'@

# Saves the game controller icon inside joy.cpl as PNGs for the tray app, since Qt only gets the plain .cpl file icon
function Save-AppIcon {
    $dir = Join-Path $Share 'icons'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    try {
        Add-Type -AssemblyName System.Drawing
        if (-not ('HtpcIconPull' -as [type])) {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class HtpcIconPull {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern uint PrivateExtractIcons(string file, int index, int cx, int cy, IntPtr[] icons, int[] ids, uint count, uint flags);
    [DllImport("user32.dll")] public static extern bool DestroyIcon(IntPtr icon);
}
'@
        }
        foreach ($size in 16, 24, 32, 48, 256) {
            $icons = New-Object IntPtr[] 1
            $ids = New-Object int[] 1
            $found = [HtpcIconPull]::PrivateExtractIcons("$env:SystemRoot\System32\joy.cpl", 0, $size, $size, $icons, $ids, 1, 0)
            if ($found -lt 1 -or $icons[0] -eq [IntPtr]::Zero) { continue }
            $bitmap = [Drawing.Icon]::FromHandle($icons[0]).ToBitmap()
            $bitmap.Save((Join-Path $dir "controller-$size.png"), [Drawing.Imaging.ImageFormat]::Png)
            $bitmap.Dispose()
            [HtpcIconPull]::DestroyIcon($icons[0]) | Out-Null
        }
    } catch {
        Write-Warning "The tray app keeps a plain icon since the controller icon could not be saved ($($_.Exception.Message))"
    }
}

# The app id matches APP_ID in suite_gui.py so the taskbar shows the window as HTPC Suite with this shortcut's icon
function New-Shortcut([string]$Path, [string]$Arguments) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $PyW
    $link.Arguments = "`"$App`" $Arguments".Trim()
    $link.WorkingDirectory = $Share
    $link.IconLocation = "$env:SystemRoot\System32\joy.cpl,0"
    $link.Save()
    try {
        if (-not ('HtpcShortcutId' -as [type])) { Add-Type -TypeDefinition $ShortcutId }
        [HtpcShortcutId]::Set($Path, 'HTPC.Suite')
    } catch {
        Write-Warning "The taskbar may show HTPC Suite as Python since its app id could not be set ($($_.Exception.Message))"
    }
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
        Invoke-Probe gh 'release', 'download', '--repo', $KioskRepo, '--pattern', $KioskAsset, '--output', $zip | Out-Null
        $tag = Invoke-Probe gh 'release', 'view', '--repo', $KioskRepo, '--json', 'tagName', '--jq', '.tagName'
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
    # The tray app checks this tag for kiosk updates, and a zip of unknown version is never checked
    $record = Join-Path $Share 'kiosk-source.json'
    if ($exe -and $tag) { [ordered]@{ release = "$tag".Trim() } | ConvertTo-Json | Set-Content -LiteralPath $record -Encoding UTF8 }
    elseif ($exe) { Remove-Item -LiteralPath $record -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $zip, $unpacked -Recurse -Force -ErrorAction SilentlyContinue
}

# Notes the git checkout and commit this install came from so the tray app can check for a newer suite
function Save-Source {
    $source = [ordered]@{ repo = $Repo; commit = '' }
    if (Get-Command git -ErrorAction SilentlyContinue) {
        $commit = Invoke-Probe git '-C', $Repo, 'rev-parse', 'HEAD'
        if ($commit) { $source.commit = $commit }
    }
    $source | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Share 'source.json') -Encoding UTF8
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

    # A venv stops working when the Python it was made from is upgraded past it or removed, so it is made again
    if ((Test-Path -LiteralPath $Py) -and -not (Invoke-Probe $Py '-c', 'import sys; print(sys.version_info >= (3, 11) or str())')) {
        Stop-TrayApp | Out-Null
        Say 'The suite Python environment is broken or too old so it is made again'
        Remove-Item -LiteralPath (Join-Path $Share 'venv') -Recurse -Force
    }
    if (-not (Test-Path -LiteralPath $Py)) {
        $base = Get-BasePython
        Say 'Making the suite its own Python environment'
        & $base -m venv (Join-Path $Share 'venv')
        if ($LASTEXITCODE -ne 0) { throw 'The suite Python environment could not be made' }
    }
    # Pinned with hashes in shared\requirements.txt, so every PC runs the same PySide6. When they already match nothing
    # changes. Otherwise the tray app stops first, since Windows can't replace files it holds open, and starts again at the end
    $requirements = Join-Path $Repo 'shared\requirements.txt'
    if ((Invoke-Probe $Py (Join-Path $PSScriptRoot 'suite\requirements_match.py'), $requirements) -ne '1') {
        Stop-TrayApp | Out-Null
        # The full PySide6 package and its Addons, from installs before the pins, are taken out so only the pinned files load
        & $Py -m pip uninstall --quiet --yes PySide6 PySide6_Addons
        Say 'Installing the pinned Python packages for the tray app'
        & $Py -m pip install --quiet --disable-pip-version-check --only-binary=:all: --require-hashes -r $requirements
        if ($LASTEXITCODE -ne 0) { throw 'The tray app packages in shared\requirements.txt could not be installed' }
    }
    # vgamepad drives the Virtual test controller part. Its own setup would install an older ViGEmBus driver beside the
    # one that part installs through winget, so that's skipped. It only ships source, so it is built here
    if (-not (Invoke-Probe $Py '-c', 'import vgamepad.win.vigem_client; print(1)')) {
        Say 'Installing vgamepad for automated controller tests'
        $env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = 'true'
        & $Py -m pip install --quiet --disable-pip-version-check --require-hashes -r (Join-Path $Repo 'shared\requirements-windows-tests.txt')
        $code = $LASTEXITCODE
        Remove-Item Env:\VGAMEPAD_SKIP_VIGEMBUS_INSTALL
        if ($code -ne 0) { Write-Warning 'vgamepad could not be installed, so automated controller tests are unavailable' }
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
    Copy-Fresh (Join-Path $Repo 'shared\steam-controller-layouts') (Join-Path $Files 'steam-layouts')
    Save-Kiosk

    Say 'Installing the HTPC Suite tray app and commands'
    $commands = @{ 'htpc-suite' = 'htpc_suite.py'; 'htpc-rom-links' = 'rom_links.py'; 'htpc-steam-games' = 'steam_games.py'; 'htpc-save-sync' = 'save_sync.py' }
    foreach ($name in $commands.Keys) {
        Set-Content -LiteralPath (Join-Path $Bin "$name.cmd") -Value "@`"$Py`" `"$(Join-Path $Share $commands[$name])`" %*" -Encoding ASCII
    }
    Add-UserPath
    Save-Source
    Save-AppIcon
    New-Shortcut $StartMenu ''
    New-Shortcut $Startup '--hidden'

    Say 'Refreshing the parts that are switched on'
    Invoke-Suite --refresh-files
    Set-Content -LiteralPath (Join-Path $Share '.installed') -Value 'installed'

    # Programs that were already here count as on, so old copies get updated before anything is switched on
    if ($NoUpdate) {
        Say 'Leaving out of date parts alone'
    } else {
        Say 'Updating parts that are out of date and keeping Steam pointed at them'
        Invoke-Suite --update
    }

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
} elseif ($FromTray) {
    # Install-Suite can also leave through exit, which skips catch but still runs finally
    $outcome = "HTPC Suite could not update, see $(Join-Path $Share 'suite-update.log')"
    try {
        Install-Suite
        $outcome = 'HTPC Suite updated'
    } catch {
        $outcome = "HTPC Suite could not update: $_"
        throw
    } finally {
        Set-Content -LiteralPath (Join-Path $Share 'suite-update.result') -Value $outcome -Encoding UTF8
        $running = Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*htpc_suite.py*' }
        if (-not $running -and (Test-Path -LiteralPath $PyW)) {
            Start-Process -FilePath $PyW -ArgumentList "`"$App`" --hidden" -WorkingDirectory $Share
        }
    }
} else {
    Install-Suite
}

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
# Windows PowerShell started from PowerShell 7 (a tray started from a pwsh prompt) inherits 7's module folders, loads
# 7's modules and loses Get-FileHash and Expand-Archive, so only its own module folders are kept
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    # PowerShell 7 keeps its modules under ...\PowerShell\7, ...\PowerShell\Modules or, from the Store,
    # WindowsApps\Microsoft.PowerShell_7..., and Windows PowerShell under ...\WindowsPowerShell, which stays
    $env:PSModulePath = (($env:PSModulePath -split ';') | Where-Object { $_ -and $_ -notmatch '(?i)\\PowerShell\\(7|Modules)|\\Microsoft\.PowerShell_' }) -join ';'
}
$Enable = ($Enable | Where-Object { $_ }) -join ','
$Disable = ($Disable | Where-Object { $_ }) -join ','
$Repo = Split-Path -Parent $PSScriptRoot
$Share = Join-Path $env:LOCALAPPDATA 'htpc-suite'
$Files = Join-Path $Share 'files'
$Bin = Join-Path $Share 'bin'
# venv is a junction to the environment in use under runtime, so every shortcut, Steam entry and task keeps this path
$Venv = Join-Path $Share 'venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$PyW = Join-Path $Venv 'Scripts\pythonw.exe'
$Runtimes = Join-Path $Share 'runtime'
$Requirements = Join-Path $Repo 'shared\requirements.txt'
# The suite's own Python, the same python-build-standalone release linux\install.sh pins, so a Python that winget
# upgrades or removes can't break the tray app as an OS Python upgrade did on Linux (BUG-25)
$RuntimePy = '3.14.10'
$RuntimeBuild = '20261110'
$RuntimeSha256 = '32b6cf90a03e2bc15fda8d2ab7ff78c4870f138887d612932650ce764efaab8f'
$RuntimeUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$RuntimeBuild/cpython-$RuntimePy+$RuntimeBuild-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
# The same imports linux\install.sh checks, without evdev, which is Linux only. No double quotes, which Windows
# PowerShell drops on the way to python
$RuntimeCheck = 'import tomllib, ctypes, tkinter, PySide6.QtWidgets, PySide6.QtNetwork; print(1)'
$App = Join-Path $Share 'htpc_suite.py'
$StartMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'HTPC Suite.lnk'
$Startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'HTPC Suite.lnk'
$KioskRepo = 'jsphgei-dot/youtube-tv-kiosk'
$KioskAsset = 'youtube-tv-kiosk-windows.zip'
$SuitePy = 'update_guard.py', 'htpc_suite.py', 'bezels.py', 'power_saving.py', 'suite_common.py', 'suite_core.py', 'suite_gui.py', 'rom_links.py', 'steam_games.py', 'vdf.py',
    'emulator_settings.py', 'screens.py', 'play.py', 'text_vdf.py', 'save_sync.py', 'ps2_cards.py', 'rom_stream.py', 'mfusepy.py', 'settings_merge.py', 'rom_keep.py', 'restart.py',
    'steam_input_check.py', 'steam_update.py', 'settings_tv.py', 'phone_hotspot.py'
$script:Failed = $false
# Problems that don't stop the install but must reach the tray's result, which a warning in the log never did
$script:Notes = @()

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

# The folder venv points at, or venv itself while it is still a plain folder from before the suite had its own Python
function Get-VenvTarget {
    $item = Get-Item -LiteralPath $Venv -Force -ErrorAction SilentlyContinue
    if (-not $item) { return $null }
    if ($item.LinkType -eq 'Junction') { return [string]@($item.Target)[0] }
    return $item.FullName
}

# Whether an environment loads what the tray app imports and, with -Pins, holds exactly the pinned packages in full
function Test-SuiteEnv([string]$Dir, [switch]$Pins) {
    if (-not $Dir) { return $false }
    $exe = Join-Path $Dir 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $exe)) { return $false }
    if ((Invoke-Probe $exe '-I', '-c', $RuntimeCheck) -ne '1') { return $false }
    if (-not $Pins) { return $true }
    return (Invoke-Probe $exe '-I', (Join-Path $PSScriptRoot 'suite\requirements_match.py'), $Requirements) -eq '1'
}

# Named by the Python and a hash of the pins, so changed pins always get a new folder, as linux\install.sh does
function Get-EnvName([string]$Kind) {
    $pins = (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash.Substring(0, 12).ToLower()
    return "env-$Kind-$pins"
}

# Downloads the pinned standalone CPython once, checks its hash and keeps it as the base the environments are made from
function Get-RuntimeBase {
    $base = Join-Path $Runtimes "cpython-$RuntimePy+$RuntimeBuild"
    $exe = Join-Path $base 'python.exe'
    if (Test-Path -LiteralPath $exe) { return $exe }
    New-Item -ItemType Directory -Force -Path $Runtimes | Out-Null
    $part = Join-Path $Runtimes ".partial-cpython-$PID"
    Remove-Item -LiteralPath $part -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Path $part | Out-Null
    try {
        Say "Installing the suite's own Python $RuntimePy"
        $tgz = Join-Path $part 'python.tar.gz'
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest $RuntimeUrl -OutFile $tgz -UseBasicParsing -TimeoutSec 120
        if ((Get-FileHash -LiteralPath $tgz -Algorithm SHA256).Hash -ne $RuntimeSha256) { throw 'the download does not match its pinned hash' }
        & tar.exe -xzf $tgz -C $part
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $part 'python\python.exe'))) { throw 'it could not be unpacked' }
        Move-Item -LiteralPath (Join-Path $part 'python') -Destination $base
        return $exe
    } catch {
        Write-Warning "Could not install the suite's own Python from $RuntimeUrl ($_)"
        return $null
    } finally {
        Remove-Item -LiteralPath $part -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# Makes a venv from BASE in a .partial folder, installs the pinned packages into it, and moves it into place only once
# it passes the checks. The environment in use is never touched, so a failed or interrupted build changes nothing
function New-SuiteEnv([string]$Base, [string]$Name) {
    $dest = Join-Path $Runtimes $Name
    if (Test-SuiteEnv $dest -Pins) { return $dest }
    New-Item -ItemType Directory -Force -Path $Runtimes | Out-Null
    $part = Join-Path $Runtimes ".partial-$Name"
    Remove-Item -LiteralPath $part -Recurse -Force -ErrorAction SilentlyContinue
    Say 'Installing the pinned Python packages for the tray app into a new environment'
    $ErrorActionPreference = 'Continue'
    & $Base -m venv $part
    $py = Join-Path $part 'Scripts\python.exe'
    if ($LASTEXITCODE -eq 0) {
        & $py -m pip install --quiet --disable-pip-version-check --only-binary=:all: --require-hashes -r $Requirements
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-SuiteEnv $part -Pins)) {
        Write-Warning "The new Python environment from $Base did not pass its checks, so it was not used"
        Remove-Item -LiteralPath $part -Recurse -Force -ErrorAction SilentlyContinue
        return $null
    }
    Install-TestTools $py
    # A folder of this name that failed its check above is replaced
    if (Test-Path -LiteralPath $dest) { Remove-Unused $dest }
    try { Move-Item -LiteralPath $part -Destination $dest -ErrorAction Stop } catch {
        Write-Warning "The new Python environment could not be moved into place ($_)"
        return $null
    }
    if (-not (Test-SuiteEnv $dest -Pins)) { return $null }
    return $dest
}

# vgamepad drives the Virtual test controller part. Its own setup would install an older ViGEmBus driver beside the
# one that part installs through winget, so that's skipped. It only ships source, so it is built here. Only PCs with
# that part turned on (its ViGEmBus driver installed) get it: turning the part on installs it too (TestController in
# suite_core.py), so an update never adds a test tool nobody asked for
function Install-TestTools([string]$Python) {
    if (-not (Get-Service -Name ViGEmBus -ErrorAction SilentlyContinue)) { return }
    if (Invoke-Probe $Python '-c', 'import vgamepad.win.vigem_client; print(1)') { return }
    Say 'Installing vgamepad for automated controller tests'
    $env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = 'true'
    $ErrorActionPreference = 'Continue'
    & $Python -m pip install --quiet --disable-pip-version-check --require-hashes -r (Join-Path $Repo 'shared\requirements-windows-tests.txt')
    $code = $LASTEXITCODE
    Remove-Item Env:\VGAMEPAD_SKIP_VIGEMBUS_INSTALL
    if ($code -ne 0) { Write-Warning 'vgamepad could not be installed, so automated controller tests are unavailable' }
}

# The order linux\install.sh picks its Python in: the pinned runtime, then the last environment that still works (an
# update that runs offline), then the Python on this PC, with a warning since a Python update can break that one
function Select-SuiteEnv {
    $base = Get-RuntimeBase
    if ($base) {
        $made = New-SuiteEnv $base (Get-EnvName "$RuntimePy+$RuntimeBuild")
        if ($made) { return $made }
    }
    $current = Get-VenvTarget
    $older = @(Get-ChildItem -LiteralPath $Runtimes -Directory -Filter 'env-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | ForEach-Object FullName)
    foreach ($dir in @($current) + $older) {
        if (Test-SuiteEnv $dir) {
            Write-Warning "Keeping the suite's Python from the last install"
            $script:Notes += "Couldn't install the suite's own Python, so the one from the last install was kept"
            return $dir
        }
    }
    Write-Warning 'Using the Python installed on this PC, so a Python update can break the tray app'
    $made = New-SuiteEnv (Get-BasePython) (Get-EnvName 'base')
    if ($made) { return $made }
    throw 'The suite could not make a working Python environment, see the warnings above'
}

# Points venv at TARGET. The tray app stops first and starts again at the end of the install
function Use-SuiteEnv([string]$Target) {
    Stop-TrayApp | Out-Null
    $item = Get-Item -LiteralPath $Venv -Force -ErrorAction SilentlyContinue
    if ($item -and $item.LinkType -eq 'Junction') {
        # Deletes only the link. The folder it pointed at stays, as the fallback and for programs still running from it
        [IO.Directory]::Delete($Venv)
    } elseif ($item) {
        # The plain venv from before. A game started through play.py may still run from it, and then it can't move
        $old = Join-Path $Runtimes "venv-old-$(Get-Date -Format yyyyMMdd-HHmmss)"
        New-Item -ItemType Directory -Force -Path $Runtimes | Out-Null
        try { Move-Item -LiteralPath $Venv -Destination $old -ErrorAction Stop } catch {
            Write-Warning "The old Python environment is in use, so the switch to the suite's own Python waits for the next update ($_)"
            $script:Notes += "Close any game and update again to finish moving to the suite's own Python"
            return
        }
    }
    New-Item -ItemType Junction -Path $Venv -Target $Target | Out-Null
    Say "The tray app now runs on $(Split-Path -Leaf $Target)"
}

# A folder a running program uses can't be moved on Windows, which tells in use folders apart. Those wait for next time
function Remove-Unused([string]$Dir) {
    $doomed = "$Dir.remove"
    Remove-Item -LiteralPath $doomed -Recurse -Force -ErrorAction SilentlyContinue
    try { Move-Item -LiteralPath $Dir -Destination $doomed -ErrorAction Stop } catch { return }
    Remove-Item -LiteralPath $doomed -Recurse -Force -ErrorAction SilentlyContinue
}

# Removes environments other than KEEP and the runtimes none of them was made from, like prune_runtimes on Linux
function Remove-OldRuntimes([string[]]$Keep) {
    if (-not (Test-Path -LiteralPath $Runtimes)) { return }
    $Keep = @($Keep | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') })
    $homes = foreach ($dir in $Keep) {
        $cfg = Join-Path $dir 'pyvenv.cfg'
        if (Test-Path -LiteralPath $cfg) {
            $m = Select-String -LiteralPath $cfg -Pattern '^home\s*=\s*(.+)$' | Select-Object -First 1
            if ($m) { $m.Matches[0].Groups[1].Value.Trim().TrimEnd('\') }
        }
    }
    foreach ($d in Get-ChildItem -LiteralPath $Runtimes -Directory -Force) {
        if ($Keep -contains $d.FullName) { continue }
        if ($d.Name -like 'cpython-*' -and $d.Name -notlike '*.remove') {
            if ($homes -notcontains $d.FullName -and $d.Name -ne "cpython-$RuntimePy+$RuntimeBuild") { Remove-Unused $d.FullName }
        } elseif ($d.Name -like '*.remove') {
            Remove-Item -LiteralPath $d.FullName -Recurse -Force -ErrorAction SilentlyContinue
        } elseif ($d.Name -like 'env-*' -or $d.Name -like 'venv-old-*') {
            Remove-Unused $d.FullName
        }
    }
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

# Starts the tray app outside Steam's job, since an install run from the Update HTPC Suite shortcut is inside it and
# Steam showed that shortcut as playing for as long as the tray app it restarted ran (BUG-21)
. (Join-Path $PSScriptRoot 'suite\start-outside-job.ps1')
function Start-TrayApp {
    Start-OutsideJob -CommandLine "`"$PyW`" `"$App`" --hidden" -Directory $Share | Out-Null
}

function Copy-Fresh([string]$From, [string]$To) {
    if (Test-Path -LiteralPath $To) { Remove-Item -LiteralPath $To -Recurse -Force }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $To) | Out-Null
    Copy-Item -LiteralPath $From -Destination $To -Recurse -Force
}

# Downloads the latest kiosk release with the GitHub token Git keeps and returns its tag, never asking for a sign in
function Get-KioskWithGit([string]$To) {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return $null }
    $saved = $env:GIT_TERMINAL_PROMPT, $env:GCM_INTERACTIVE
    $env:GIT_TERMINAL_PROMPT = '0'
    $env:GCM_INTERACTIVE = 'never'
    try {
        $cred = "protocol=https`nhost=github.com`n`n" | git credential fill 2>$null
        $token = "$($cred | Where-Object { $_ -like 'password=*' } | Select-Object -First 1)" -replace '^password=', ''
        if (-not $token) { return $null }
        $headers = @{ Authorization = "Bearer $token"; 'User-Agent' = 'htpc-suite' }
        $release = Invoke-RestMethod "https://api.github.com/repos/$KioskRepo/releases/latest" -Headers $headers -TimeoutSec 15
        $script:KioskRelease = $release
        $asset = $release.assets | Where-Object { $_.name -eq $KioskAsset } | Select-Object -First 1
        if (-not $asset) { return $null }
        $headers.Accept = 'application/octet-stream'
        Invoke-WebRequest $asset.url -Headers $headers -OutFile $To -UseBasicParsing
        return $release.tag_name
    } catch {
        Remove-Item -LiteralPath $To -Force -ErrorAction SilentlyContinue
        return $null
    } finally {
        $env:GIT_TERMINAL_PROMPT, $env:GCM_INTERACTIVE = $saved
    }
}

# Stages the kiosk from -KioskZip or the latest release and keeps the last copy when neither works
function Save-Kiosk {
    $zip = Join-Path $env:TEMP 'htpc-suite-kiosk.zip'
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    $script:KioskRelease = $null
    if ($KioskZip) {
        Copy-Item -LiteralPath $KioskZip -Destination $zip
    } elseif (Get-Command gh -ErrorAction SilentlyContinue) {
        $tag = Invoke-Probe gh 'api', "repos/$KioskRepo/releases/latest", '--jq', '.tag_name'
        if ($tag) { Invoke-Probe gh 'release', 'download', "$tag".Trim(), '--repo', $KioskRepo, '--pattern', $KioskAsset, '--output', $zip | Out-Null }
    }
    if (-not (Test-Path -LiteralPath $zip)) { $tag = Get-KioskWithGit $zip }
    if (-not (Test-Path -LiteralPath $zip)) {
        try { Invoke-WebRequest "https://github.com/$KioskRepo/releases/latest/download/$KioskAsset" -OutFile $zip -UseBasicParsing } catch { }
    }
    # Without a tag the kiosk is never checked for updates again, so a download without gh asks the API for it
    if (-not $KioskZip -and -not $tag -and (Test-Path -LiteralPath $zip)) {
        try { $tag = (Invoke-RestMethod "https://api.github.com/repos/$KioskRepo/releases/latest" -TimeoutSec 15).tag_name } catch { }
    }
    if (-not (Test-Path -LiteralPath $zip)) {
        Write-Warning 'Could not get the YouTube TV kiosk release (sign in to GitHub in Git or with gh auth login, or pass -KioskZip FILE)'
        $script:Notes += "Couldn't download the YouTube TV kiosk, so the last copy was kept"
        return
    }
    # GitHub records a SHA-256 for each release file when it's uploaded, which a download has to match
    if (-not $KioskZip) {
        $release = $script:KioskRelease
        $where = if ($tag) { "tags/$("$tag".Trim())" } else { 'latest' }
        if (-not $release -and (Get-Command gh -ErrorAction SilentlyContinue)) {
            $json = Invoke-Probe gh 'api', "repos/$KioskRepo/releases/$where"
            if ($json) { try { $release = $json | ConvertFrom-Json } catch { } }
        }
        if (-not $release) {
            try { $release = Invoke-RestMethod "https://api.github.com/repos/$KioskRepo/releases/$where" -TimeoutSec 15 } catch { }
        }
        $wanted = ($release.assets | Where-Object name -eq $KioskAsset).digest
        $found = 'sha256:' + (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
        if (-not $wanted -or "$wanted".Trim() -ne $found) {
            Write-Warning "The YouTube TV kiosk download didn't match its release, so it wasn't used"
            $script:Notes += "Couldn't verify the YouTube TV kiosk download, so the last copy was kept"
            Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
            return
        }
    }
    $unpacked = Join-Path $env:TEMP 'htpc-suite-kiosk'
    Remove-Item -LiteralPath $unpacked -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -LiteralPath $zip -DestinationPath $unpacked
    $exe = Get-ChildItem -LiteralPath $unpacked -Recurse -Filter 'youtube-tv-kiosk.exe' | Select-Object -First 1
    if ($exe) { Copy-Fresh $exe.DirectoryName (Join-Path $Files 'youtube-tv-kiosk\youtube-tv-kiosk') }
    else {
        Write-Warning 'The kiosk release has no youtube-tv-kiosk.exe'
        $script:Notes += "Couldn't update the YouTube TV kiosk, since its release has no youtube-tv-kiosk.exe"
    }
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
    Say 'Turning on the shared ROM folder'
    $details | ConvertTo-Json -Compress | & $Py $App --enable rom-share --params-stdin
    if ($LASTEXITCODE -ne 0) { $script:Failed = $true }
}

function Install-Suite {
    $first = -not (Test-Path -LiteralPath (Join-Path $Share '.installed'))
    Say ($(if ($first) { 'Installing the htpc suite' } else { 'Updating the htpc suite' }))
    New-Item -ItemType Directory -Force -Path $Share, $Files, $Bin | Out-Null

    # The pinned packages go into a new environment that is only used once it passes the checks, and the one in use is
    # never changed in place. Patching it in place is what broke PySide6 (BUG-26)
    $previous = Get-VenvTarget
    $target = Select-SuiteEnv
    if ($target -ne $previous) { Use-SuiteEnv $target }
    Remove-OldRuntimes @((Get-VenvTarget), $previous, $target)
    Install-TestTools $Py

    Say 'Staging the opt in parts'
    foreach ($f in @($SuitePy) + 'CHANGELOG.md', 'release-signers', 'release-pins', 'touch-games.txt') { Copy-Item -LiteralPath (Join-Path $Repo "shared\suite\$f") -Destination $Share -Force }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'suite\htpc-suite-helper.ps1') -Destination $Share -Force
    New-Item -ItemType Directory -Force -Path (Join-Path $Files 'config'), (Join-Path $Files 'l3r3-quit'), (Join-Path $Files 'controller-wake') | Out-Null
    foreach ($f in 'rom-links.toml', 'steam-games.toml') {
        Copy-Item -LiteralPath (Join-Path $Repo "shared\suite\$f") -Destination (Join-Path $Files 'config') -Force
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'install-l3r3-quit.ps1') -Destination (Join-Path $Files 'l3r3-quit') -Force
    Copy-Fresh (Join-Path $PSScriptRoot 'l3r3-quit') (Join-Path $Files 'l3r3-quit\l3r3-quit')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'enable-controller-wake.ps1') -Destination (Join-Path $Files 'controller-wake') -Force
    Copy-Fresh (Join-Path $Repo 'shared\steam-controller-layouts') (Join-Path $Files 'steam-layouts')
    Copy-Fresh (Join-Path $Repo 'shared\steam-art') (Join-Path $Files 'steam-art')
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

    Say 'Refreshing the parts that are turned on'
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
        Say 'Turning on every part'
        Invoke-Suite --all
    } elseif ($Enable) {
        Say "Turning on $Enable"
        Invoke-Suite --enable $Enable
    }
    if ($Disable) {
        Say "Turning off $Disable"
        Invoke-Suite --disable $Disable
    }
    $profilePath = Join-Path $env:USERPROFILE '.config\htpc-suite\provision.toml'
    $provisioned = $first -and -not ($Enable -or $All -or $RomShare) -and (Test-Path -LiteralPath $profilePath)
    if ($provisioned) {
        Say "Setting up from the profile in $profilePath"
        Invoke-Suite --provision
    }

    if (Stop-TrayApp) { Say 'Restarting the running tray app' }
    Start-TrayApp
    if ($script:Failed) {
        Write-Warning 'Some parts could not be changed, see above'
        exit 1
    } elseif ($first -and -not ($Enable -or $All -or $RomShare -or $provisioned)) {
        Say 'Done. Everything starts off, so open HTPC Suite from the Start menu or run this with -List to choose what to turn on'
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
        if ($script:Failed) {
            Write-Warning 'Some parts could not be put back, see above, so nothing was removed. Close any open games and emulators, then run the uninstall again'
            return
        }
    }
    Remove-Item -LiteralPath $StartMenu, $Startup -Force -ErrorAction SilentlyContinue
    Remove-UserPath
    # The venv junction goes first, so the recursive delete never walks through a link
    if ((Get-Item -LiteralPath $Venv -Force -ErrorAction SilentlyContinue).LinkType -eq 'Junction') { [IO.Directory]::Delete($Venv) }
    # Copies emulator saves and save backups to Documents before the suite folder is removed
    $kept = Join-Path ([Environment]::GetFolderPath('MyDocuments')) ('HTPC Suite saves ' + (Get-Date -Format 'yyyy-MM-dd HHmm'))
    foreach ($name in 'program-data', 'save-backups') {
        $source = Join-Path $Share $name
        if (-not (Test-Path -LiteralPath $source)) { continue }
        robocopy $source (Join-Path $kept $name) /E /XJ /COPY:DAT /DCOPY:T /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) {
            Write-Warning "Couldn't copy $source to $kept, so the suite's folder was left in place. Copy it yourself, then run the uninstall again"
            return
        }
    }
    if (Test-Path -LiteralPath $kept) { Say "Your emulator saves and save backups are in $kept" }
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
        $outcome = (@($script:Notes) + 'HTPC Suite updated') -join "`n"
    } catch {
        $outcome = "HTPC Suite could not update: $_"
        throw
    } finally {
        Set-Content -LiteralPath (Join-Path $Share 'suite-update.result') -Value $outcome -Encoding UTF8
        $running = Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*htpc_suite.py*' }
        if (-not $running -and (Test-Path -LiteralPath $PyW)) {
            Start-TrayApp
        }
    }
} else {
    Install-Suite
}

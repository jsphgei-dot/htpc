<#
Installs the L3 + R3 quit helper: copies l3r3-quit.exe to
%LOCALAPPDATA%\Programs\l3r3-quit and registers a scheduled task that starts it
at logon and keeps it running.

The task runs with highest privileges on purpose: Windows blocks a normal
program from closing an elevated window, and the popups this helper exists for
(installers, updaters, admin prompts) are often elevated.

Run from an elevated PowerShell. -Uninstall removes the task and the files.
#>
[CmdletBinding()]
param(
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$TaskName = 'L3R3 Quit'
$InstallDir = Join-Path $env:LOCALAPPDATA 'Programs\l3r3-quit'
$Exe = Join-Path $InstallDir 'l3r3-quit.exe'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this from an elevated PowerShell (Run as administrator).'
}

if ($Uninstall) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Get-Process -Name 'l3r3-quit' -ErrorAction SilentlyContinue | Stop-Process -Force
    Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Output 'L3 + R3 quit helper removed.'
    return
}

# Always built from the source next to this script, so an update to the source reaches the installed exe
$built = Join-Path $PSScriptRoot 'l3r3-quit.exe'
Remove-Item -LiteralPath $built -Force -ErrorAction SilentlyContinue
& cmd.exe /c (Join-Path $PSScriptRoot 'l3r3-quit\build.cmd')
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $built)) { throw 'Build failed. See the compiler output above.' }

# The same digest suite_core.source_digest makes, so the suite can tell when the installed exe is behind its source
$sources = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'l3r3-quit') -Filter '*.cs' | Sort-Object Name
$joined = ($sources | ForEach-Object { (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }) -join ''
$sha = [Security.Cryptography.SHA256]::Create()
$stamp = -join ($sha.ComputeHash([Text.Encoding]::ASCII.GetBytes($joined)) | ForEach-Object { $_.ToString('x2') })

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Get-Process -Name 'l3r3-quit' -ErrorAction SilentlyContinue | Stop-Process -Force
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item -LiteralPath $built -Destination $Exe -Force
Set-Content -LiteralPath (Join-Path $InstallDir 'source.sha256') -Value $stamp -Encoding ASCII

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $Exe
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
# No time limit (the default stops tasks after 3 days), keep running on
# battery, and restart within a minute if it ever exits unexpectedly.
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $taskPrincipal `
    -Settings $settings -Description 'L3 + R3 on any controller closes the focused window (Alt+F4).' -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Output "Installed to $InstallDir and started. It runs at every logon."
Write-Output "Log: $(Join-Path $env:LOCALAPPDATA 'l3r3-quit\l3r3-quit.log')"

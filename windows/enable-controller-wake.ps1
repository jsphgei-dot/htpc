<#
Lets controllers wake the PC from sleep: the Windows side of the Linux udev
wake rule. Arms every device that can wake the PC and whose name matches
-Match, then lists what's armed.

The BIOS must also allow USB wake from sleep, and the controller itself must
support it (wired controllers usually do; many Bluetooth ones, like the 8BitDo,
can't). Run from an elevated PowerShell.
#>
[CmdletBinding()]
param(
    # Device names to arm, as a regular expression.
    [string]$Match = 'controller|xbox|gamepad|xinput|game pad',
    # Disarms the matching devices instead
    [switch]$Disable
)

$ErrorActionPreference = 'Stop'
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this from an elevated PowerShell (Run as administrator).'
}

if ($Disable) {
    foreach ($device in @(powercfg /devicequery wake_armed | Where-Object { $_ -and $_ -ne 'NONE' -and $_ -match $Match })) {
        powercfg /devicedisablewake "$device"
        if ($LASTEXITCODE -eq 0) { Write-Output "Wake disabled: $device" } else { Write-Warning "Could not disable wake: $device" }
    }
    return
}

$candidates = @(powercfg /devicequery wake_programmable | Where-Object { $_ -and $_ -ne 'NONE' -and $_ -match $Match })
if ($candidates.Count -eq 0) {
    Write-Warning "No wake capable devices match '$Match'. Plug the controller in, or check the names with: powercfg /devicequery wake_programmable"
}
foreach ($device in $candidates) {
    powercfg /deviceenablewake "$device"
    if ($LASTEXITCODE -eq 0) { Write-Output "Wake enabled: $device" } else { Write-Warning "Could not enable wake: $device" }
}

Write-Output ''
Write-Output 'Devices currently allowed to wake the PC:'
powercfg /devicequery wake_armed

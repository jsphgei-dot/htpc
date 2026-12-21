# Elevated side of the htpc suite on Windows that takes enable or disable and one fixed component name
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('enable', 'disable')][string]$Action,
    [Parameter(Mandatory)][ValidateSet('l3r3-quit', 'controller-wake', 'developer-mode', 'virtual-screen')][string]$Component
)

$ErrorActionPreference = 'Stop'
$files = Join-Path $PSScriptRoot 'files'

switch ($Component) {
    'l3r3-quit' {
        $script = Join-Path $files 'l3r3-quit\install-l3r3-quit.ps1'
        if ($Action -eq 'enable') { & $script } else { & $script -Uninstall }
    }
    'controller-wake' {
        $script = Join-Path $files 'controller-wake\enable-controller-wake.ps1'
        if ($Action -eq 'enable') { & $script } else { & $script -Disable }
    }
    'developer-mode' {
        $key = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock'
        if (-not (Test-Path $key)) { New-Item $key | Out-Null }
        Set-ItemProperty $key AllowDevelopmentWithoutDevLicense ([int]($Action -eq 'enable')) -Type DWord
    }
    'virtual-screen' {
        $script = Join-Path $files 'virtual-screen\install-virtual-screen.ps1'
        if ($Action -eq 'enable') { & $script -Share $PSScriptRoot } else { & $script -Uninstall }
    }
}

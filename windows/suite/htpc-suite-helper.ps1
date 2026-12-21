# Elevated side of the htpc suite on Windows that takes enable or disable and one fixed component name
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('enable', 'disable')][string]$Action,
    [Parameter(Mandatory)][ValidateSet('l3r3-quit', 'controller-wake', 'developer-mode', 'phone-hotspot', 'virtual-screen')][string]$Component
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
    # Windows treats the Mobile hotspot as a public network, so the phone reaches Sunshine there only with this rule
    'phone-hotspot' {
        $rule = 'htpc-suite-phone-hotspot'
        Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        if ($Action -eq 'enable') {
            New-NetFirewallRule -Name $rule -DisplayName 'HTPC Suite phone WiFi network' -Direction Inbound -Action Allow -Profile Any `
                -Program (Join-Path $PSScriptRoot 'sunshine\app\sunshine.exe') -LocalAddress 192.168.137.1 -RemoteAddress 192.168.137.0/24 | Out-Null
        }
    }
}

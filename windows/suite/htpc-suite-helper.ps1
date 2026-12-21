# Elevated side of the htpc suite on Windows that takes enable or disable and one fixed component name
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('enable', 'disable')][string]$Action,
    [Parameter(Mandatory)][ValidateSet('l3r3-quit', 'controller-wake', 'developer-mode', 'phone-hotspot', 'virtual-screen', 'autologin', 'winfsp')][string]$Component,
    # Automatic sign in only: the account and password, encrypted so only the account that asked can read them
    [string]$Secret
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
    # Winlogon signs the account in at startup, with the password kept as the LSA secret DefaultPassword like Windows' own
    # setting keeps it, never as text in the registry. Windows Hello only sign in hides the setting, so it's off meanwhile
    'autologin' {
        Add-Type -AssemblyName System.Security
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class HtpcLsaSecret {
    [StructLayout(LayoutKind.Sequential)] struct Text { public ushort Length; public ushort MaximumLength; public IntPtr Buffer; }
    [StructLayout(LayoutKind.Sequential)] struct Attributes { public int Length; public IntPtr Root; public IntPtr Name; public uint Flags; public IntPtr Security; public IntPtr Quality; }
    [DllImport("advapi32.dll")] static extern uint LsaOpenPolicy(IntPtr system, ref Attributes attributes, uint access, out IntPtr policy);
    [DllImport("advapi32.dll")] static extern uint LsaStorePrivateData(IntPtr policy, ref Text key, IntPtr data);
    [DllImport("advapi32.dll")] static extern uint LsaClose(IntPtr policy);
    [DllImport("advapi32.dll")] static extern int LsaNtStatusToWinError(uint status);
    const uint NotFound = 0xC0000034;
    static Text Make(string s, out IntPtr memory) {
        memory = Marshal.StringToHGlobalUni(s);
        return new Text { Length = (ushort)(s.Length * 2), MaximumLength = (ushort)(s.Length * 2 + 2), Buffer = memory };
    }
    // A null value deletes the secret
    public static void Store(string name, string value) {
        var attributes = new Attributes();
        attributes.Length = Marshal.SizeOf(attributes);
        IntPtr policy;
        uint status = LsaOpenPolicy(IntPtr.Zero, ref attributes, 0x000F0FFF, out policy);
        if (status != 0) throw new Win32Exception(LsaNtStatusToWinError(status));
        IntPtr keyMemory, valueMemory = IntPtr.Zero, data = IntPtr.Zero;
        Text key = Make(name, out keyMemory);
        try {
            if (value != null) {
                Text text = Make(value, out valueMemory);
                data = Marshal.AllocHGlobal(Marshal.SizeOf(text));
                Marshal.StructureToPtr(text, data, false);
            }
            status = LsaStorePrivateData(policy, ref key, data);
            if (status != 0 && !(value == null && status == NotFound)) throw new Win32Exception(LsaNtStatusToWinError(status));
        } finally {
            Marshal.FreeHGlobal(keyMemory);
            if (valueMemory != IntPtr.Zero) Marshal.ZeroFreeGlobalAllocUnicode(valueMemory);
            if (data != IntPtr.Zero) Marshal.FreeHGlobal(data);
            LsaClose(policy);
        }
    }
}
'@
        $winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
        $passwordless = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device'
        $mine = 'HKLM:\SOFTWARE\HTPC\Autologin'
        Remove-ItemProperty $winlogon DefaultPassword -ErrorAction SilentlyContinue
        if ($Action -eq 'enable') {
            try {
                $sealed = [IO.File]::ReadAllBytes($Secret)
            } finally {
                Remove-Item -LiteralPath $Secret -ErrorAction SilentlyContinue
            }
            $plain = [Security.Cryptography.ProtectedData]::Unprotect($sealed, $null, 'CurrentUser')
            $account = [Text.Encoding]::UTF8.GetString($plain) | ConvertFrom-Json
            [Array]::Clear($plain, 0, $plain.Length)
            [HtpcLsaSecret]::Store('DefaultPassword', [string]$account.password)
            Set-ItemProperty $winlogon DefaultUserName ([string]$account.user) -Type String
            if ($account.domain) { Set-ItemProperty $winlogon DefaultDomainName ([string]$account.domain) -Type String }
            else { Remove-ItemProperty $winlogon DefaultDomainName -ErrorAction SilentlyContinue }
            Remove-ItemProperty $winlogon AutoLogonCount -ErrorAction SilentlyContinue
            Set-ItemProperty $winlogon AutoAdminLogon '1' -Type String
            $before = (Get-ItemProperty $passwordless -ErrorAction SilentlyContinue).DevicePasswordLessBuildVersion
            if ($null -ne $before -and $before -ne 0) {
                if (-not (Test-Path $mine)) { New-Item $mine -Force | Out-Null }
                if ($null -eq (Get-ItemProperty $mine -ErrorAction SilentlyContinue).PasswordLessBefore) {
                    Set-ItemProperty $mine PasswordLessBefore $before -Type DWord
                }
                Set-ItemProperty $passwordless DevicePasswordLessBuildVersion 0 -Type DWord
            }
        } else {
            Set-ItemProperty $winlogon AutoAdminLogon '0' -Type String
            [HtpcLsaSecret]::Store('DefaultPassword', $null)
            $before = (Get-ItemProperty $mine -ErrorAction SilentlyContinue).PasswordLessBefore
            if ($null -ne $before) { Set-ItemProperty $passwordless DevicePasswordLessBuildVersion $before -Type DWord }
            Remove-Item $mine -ErrorAction SilentlyContinue
        }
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
    # WinFsp for the game streaming cache, from the MSI the suite downloaded, checked again here against its pin and signer
    'winfsp' {
        if ($Action -eq 'enable') {
            $msi = Join-Path $PSScriptRoot 'downloads\winfsp.msi'
            $pin = Get-Content (Join-Path $PSScriptRoot 'release-pins') | Where-Object { $_ -match '^winfsp\s' } | Select-Object -First 1
            $digest = ($pin -split '\s+')[3]
            if (-not $digest -or (Get-FileHash $msi -Algorithm SHA256).Hash -ne $digest) { throw 'the WinFsp installer does not match its pin' }
            $signature = Get-AuthenticodeSignature $msi
            if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '^CN=NAVIMATICS LLC,') { throw 'the WinFsp installer is not signed by its maker' }
            $p = Start-Process msiexec.exe -ArgumentList '/i', "`"$msi`"", '/qn', '/norestart' -Wait -PassThru
            if ($p.ExitCode -notin 0, 3010) { throw "the WinFsp installer failed with code $($p.ExitCode)" }
        } else {
            $uninstall = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
            Get-ItemProperty $uninstall -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'WinFsp *' -and $_.PSChildName -like '{*}' } | ForEach-Object {
                $p = Start-Process msiexec.exe -ArgumentList '/x', $_.PSChildName, '/qn', '/norestart' -Wait -PassThru
                if ($p.ExitCode -notin 0, 3010) { throw "removing WinFsp failed with code $($p.ExitCode)" }
            }
        }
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

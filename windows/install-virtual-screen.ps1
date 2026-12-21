# Installs or removes the virtual screen driver from virtual-display-htpc. The suite's elevated helper runs it.
# Everything it adds (a certificate that signed only this build, the driver, its device and a registry key) goes on removal
[CmdletBinding()]
param(
    [string]$Share,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$Key = 'HKLM:\SOFTWARE\HTPC\VirtualDisplay'
$HardwareId = 'Root\HtpcVDD'
$Stores = 'Root', 'TrustedPublisher'

function Remove-VirtualScreen {
    Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains $HardwareId } | ForEach-Object {
        pnputil.exe /remove-device $_.InstanceId | Out-Null
        if ($LASTEXITCODE -notin 0, 3010) { throw "Couldn't remove the virtual screen device (pnputil $LASTEXITCODE)" }
    }
    # The driver's own copy in the driver store, found by the file only it has
    foreach ($inf in Get-ChildItem "$env:SystemRoot\INF\oem*.inf") {
        if (Select-String -LiteralPath $inf.FullName -SimpleMatch 'HtpcVDD.dll' -Quiet) {
            pnputil.exe /delete-driver $inf.Name /uninstall /force | Out-Null
            if ($LASTEXITCODE -notin 0, 3010) { throw "Couldn't remove the virtual screen driver (pnputil $LASTEXITCODE)" }
        }
    }
    $thumbprint = (Get-ItemProperty $Key -ErrorAction SilentlyContinue).Certificate
    if ($thumbprint -match '^[0-9A-F]{40}$') {
        foreach ($store in $Stores) { Remove-Item "Cert:\LocalMachine\$store\$thumbprint" -ErrorAction SilentlyContinue }
    }
    Remove-Item $Key -Recurse -ErrorAction SilentlyContinue
    # The parent key goes too once nothing else is in it
    $parent = Get-Item (Split-Path $Key) -ErrorAction SilentlyContinue
    if ($parent -and -not $parent.SubKeyCount -and -not $parent.ValueCount) { Remove-Item $parent.PSPath }
}

if ($Uninstall) { Remove-VirtualScreen; return }

$pin = Get-Content (Join-Path $Share 'release-pins') | Where-Object { $_ -match '^virtual-screen (\S+) ([0-9a-f]{64})$' } | Select-Object -First 1
if (-not $pin) { throw 'This suite version names no virtual screen release' }
$null, $release, $digest = $pin -split ' '

# Checked and unpacked where only administrators can write, so nothing can swap the files in between
$work = Join-Path $env:SystemRoot "Temp\htpc-virtual-screen-$([guid]::NewGuid())"
New-Item -ItemType Directory $work | Out-Null
icacls.exe $work /inheritance:r /grant '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE) { throw "Couldn't protect $work" }
try {
    $zip = Join-Path $work 'driver.zip'
    Copy-Item -LiteralPath (Join-Path $Share 'downloads\virtual-screen\virtual-display-htpc-x64.zip') $zip
    if ((Get-FileHash $zip).Hash -ne $digest) { throw "The virtual screen download isn't the one this suite version names" }
    Expand-Archive $zip $work
    $package = Join-Path $work 'htpc-virtual-display'
    $certificate = New-Object Security.Cryptography.X509Certificates.X509Certificate2 (Join-Path $package 'HtpcVDD.cer')
    # Refuses a certificate that could vouch for others
    $basic = $certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.19' }
    if (-not $basic -or $basic.CertificateAuthority) { throw 'The virtual screen certificate can sign other certificates' }

    Remove-VirtualScreen
    New-Item $Key -Force | Out-Null
    Set-ItemProperty $Key Certificate $certificate.Thumbprint
    try {
        foreach ($store in $Stores) { Import-Certificate (Join-Path $package 'HtpcVDD.cer') -CertStoreLocation "Cert:\LocalMachine\$store" | Out-Null }
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class HtpcDevice {
    [StructLayout(LayoutKind.Sequential)]
    struct Data { public int Size; public Guid Class; public int Instance; public IntPtr Reserved; }
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern IntPtr SetupDiCreateDeviceInfoList(ref Guid cls, IntPtr parent);
    [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool SetupDiCreateDeviceInfoW(IntPtr set, string name, ref Guid cls, string text, IntPtr parent, int flags, ref Data data);
    [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool SetupDiSetDeviceRegistryPropertyW(IntPtr set, ref Data data, int property, byte[] value, int size);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiCallClassInstaller(int function, IntPtr set, ref Data data);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiDestroyDeviceInfoList(IntPtr set);
    [DllImport("newdev.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool UpdateDriverForPlugAndPlayDevicesW(IntPtr parent, string id, string inf, int flags, out bool reboot);
    static void Check(bool ok) { if (!ok) throw new Win32Exception(Marshal.GetLastWin32Error()); }
    public static void Install(string id, string inf) {
        var display = new Guid("4d36e968-e325-11ce-bfc1-08002be10318");
        IntPtr set = SetupDiCreateDeviceInfoList(ref display, IntPtr.Zero);
        Check(set != new IntPtr(-1));
        try {
            var data = new Data();
            data.Size = Marshal.SizeOf(typeof(Data));
            Check(SetupDiCreateDeviceInfoW(set, "HTPCVirtualScreen", ref display, null, IntPtr.Zero, 1, ref data));
            byte[] ids = System.Text.Encoding.Unicode.GetBytes(id + "\0\0");
            Check(SetupDiSetDeviceRegistryPropertyW(set, ref data, 1, ids, ids.Length));
            Check(SetupDiCallClassInstaller(0x19, set, ref data));
        } finally { SetupDiDestroyDeviceInfoList(set); }
        bool reboot;
        Check(UpdateDriverForPlugAndPlayDevicesW(IntPtr.Zero, id, inf, 1, out reboot));
    }
}
'@
        [HtpcDevice]::Install($HardwareId, (Join-Path $package 'HtpcVDD.inf'))
        Set-ItemProperty $Key Release $release
    } catch {
        $problem = $_
        try { Remove-VirtualScreen } catch { Write-Warning $_ }
        throw $problem
    }
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}

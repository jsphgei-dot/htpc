# Shares a games folder on this PC with the other HTPC Suite PCs and writes htpc-share.zip with what they need
# Run as powershell -ExecutionPolicy Bypass -File share-setup.ps1 [folder] [-Name ROMs] or with -Undo
param([string]$Folder, [string]$Name, [switch]$Undo)
# Saved as share-uninstall.ps1 it only undoes the share
if ((Split-Path -Leaf $PSCommandPath) -like 'share-uninstall*') { $Undo = $true }
$ErrorActionPreference = 'Stop'
$Account = 'htpc-share'
$StateDir = Join-Path $env:ProgramData 'htpc-share'
$StateFile = Join-Path $StateDir 'state.json'
$RuleName = 'htpc-share-smb'
$HiddenUsers = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'
$Consoles = @('3DS ROMs', 'NDS ROMs', 'GBA ROMs', 'NES ROMs', 'SNES ROMs', 'N64 ROMs\Keep', 'Wii ROMs', 'PS2 ROMs', 'Wii U ROMs')
$Writable = @('Saves', 'HTPC Suite')
$Tailscale = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host 'share-setup changes system settings, so Windows asks for permission'
    $arguments = @('-NoProfile', '-NoExit', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"")
    if ($Folder) { $arguments += "`"$Folder`"" }
    if ($Name) { $arguments += @('-Name', "`"$Name`"") }
    if ($Undo) { $arguments += '-Undo' }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $arguments
    exit
}

Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;
using System.Security.Cryptography;

// Writes a zip with the classic zip password that File Explorer and every unzip tool can open
public static class HtpcShareZip {
    static uint[] table = MakeTable();

    static uint[] MakeTable() {
        uint[] made = new uint[256];
        for (uint entry = 0; entry < 256; entry++) {
            uint value = entry;
            for (int bit = 0; bit < 8; bit++) {
                value = (value & 1) != 0 ? 0xEDB88320u ^ (value >> 1) : value >> 1;
            }
            made[entry] = value;
        }
        return made;
    }

    static uint Update(uint crc, byte value) {
        return table[(crc ^ value) & 0xFF] ^ (crc >> 8);
    }

    static uint Crc(byte[] data) {
        uint crc = 0xFFFFFFFFu;
        foreach (byte value in data) { crc = Update(crc, value); }
        return crc ^ 0xFFFFFFFFu;
    }

    public static void Write(string path, string password, string[] names, byte[][] contents) {
        MemoryStream entries = new MemoryStream();
        MemoryStream central = new MemoryStream();
        DateTime now = DateTime.Now;
        ushort dosTime = (ushort)(now.Hour << 11 | now.Minute << 5 | now.Second / 2);
        ushort dosDate = (ushort)((now.Year - 1980) << 9 | now.Month << 5 | now.Day);
        RandomNumberGenerator random = RandomNumberGenerator.Create();
        BinaryWriter local = new BinaryWriter(entries);
        BinaryWriter directory = new BinaryWriter(central);
        for (int index = 0; index < names.Length; index++) {
            byte[] data = contents[index];
            byte[] name = Encoding.UTF8.GetBytes(names[index]);
            uint crc = Crc(data);
            uint[] keys = { 0x12345678u, 0x23456789u, 0x34567890u };
            foreach (byte value in Encoding.UTF8.GetBytes(password)) { UpdateKeys(keys, value); }
            byte[] plain = new byte[12 + data.Length];
            random.GetBytes(plain, 0, 11);
            plain[11] = (byte)(crc >> 24);
            Array.Copy(data, 0, plain, 12, data.Length);
            byte[] secret = new byte[plain.Length];
            for (int position = 0; position < plain.Length; position++) {
                uint temp = (keys[2] | 2) & 0xFFFF;
                secret[position] = (byte)(plain[position] ^ ((temp * (temp ^ 1)) >> 8));
                UpdateKeys(keys, plain[position]);
            }
            uint offset = (uint)entries.Length;
            local.Write(0x04034B50u);
            WriteFields(local, dosTime, dosDate, crc, secret.Length, data.Length, name.Length);
            local.Write(name);
            local.Write(secret);
            directory.Write(0x02014B50u);
            directory.Write((ushort)20);
            WriteFields(directory, dosTime, dosDate, crc, secret.Length, data.Length, name.Length);
            directory.Write((ushort)0);
            directory.Write((ushort)0);
            directory.Write((ushort)0);
            directory.Write(0u);
            directory.Write(offset);
            directory.Write(name);
        }
        using (FileStream file = File.Create(path)) {
            BinaryWriter writer = new BinaryWriter(file);
            writer.Write(entries.ToArray());
            writer.Write(central.ToArray());
            writer.Write(0x06054B50u);
            writer.Write((ushort)0);
            writer.Write((ushort)0);
            writer.Write((ushort)names.Length);
            writer.Write((ushort)names.Length);
            writer.Write((uint)central.Length);
            writer.Write((uint)entries.Length);
            writer.Write((ushort)0);
        }
    }

    static void WriteFields(BinaryWriter writer, ushort dosTime, ushort dosDate, uint crc, int packed, int size, int nameLength) {
        writer.Write((ushort)20);
        writer.Write((ushort)1);
        writer.Write((ushort)0);
        writer.Write(dosTime);
        writer.Write(dosDate);
        writer.Write(crc);
        writer.Write((uint)packed);
        writer.Write((uint)size);
        writer.Write((ushort)nameLength);
        writer.Write((ushort)0);
    }

    static void UpdateKeys(uint[] keys, byte value) {
        keys[0] = Update(keys[0], value);
        keys[1] = (keys[1] + (keys[0] & 0xFF)) * 134775813u + 1;
        keys[2] = Update(keys[2], (byte)(keys[1] >> 24));
    }
}
'@

function New-SharePassword {
    $letters = [char[]]'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    while ($true) {
        $bytes = New-Object byte[] 40
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $chars = foreach ($value in $bytes) { if ($value -lt 248) { $letters[$value % $letters.Length] } }
        if ($chars.Count -lt 20) { continue }
        $password = -join $chars[0..19]
        if ($password -cmatch '[a-z]' -and $password -cmatch '[A-Z]' -and $password -match '[0-9]') { return $password }
    }
}

function New-ZipPassword {
    $letters = [char[]]'abcdefghjkmnpqrstuvwxyz23456789'
    $bytes = New-Object byte[] 8
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $chars = foreach ($value in $bytes) { $letters[$value % $letters.Length] }
    return (-join $chars[0..3]) + '-' + (-join $chars[4..7])
}

function Read-State {
    if (Test-Path -LiteralPath $StateFile) { return Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json }
    return $null
}

function Save-State($state) {
    if (-not (Test-Path -LiteralPath $StateDir)) {
        New-Item -ItemType Directory -Path $StateDir | Out-Null
        & icacls.exe $StateDir /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null
    }
    $state | ConvertTo-Json | Set-Content -LiteralPath $StateFile -Encoding UTF8
}

function Undo-Share($state) {
    if (-not $state) { return }
    if ($state.share) { Remove-SmbShare -Name $state.share -Force -ErrorAction SilentlyContinue }
    if ($state.firewall) { Remove-NetFirewallRule -Name $RuleName -ErrorAction SilentlyContinue }
    if ($state.acl) {
        $who = "$env:COMPUTERNAME\$Account"
        foreach ($sub in $Writable) { & icacls.exe (Join-Path $state.folder $sub) /remove $who /T /C /Q | Out-Null }
        & icacls.exe $state.folder /remove $who /C /Q | Out-Null
    }
    if ($state.hidden) { Remove-ItemProperty -Path $HiddenUsers -Name $Account -ErrorAction SilentlyContinue }
    if ($state.userCreated) { Remove-LocalUser -Name $Account -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $StateFile -ErrorAction SilentlyContinue
}

function Set-Share($folder, $shareName, $password) {
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) { throw "$folder isn't a folder" }
    if ($shareName -notmatch '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$') { throw 'The share name can only have letters, numbers, spaces, dots, dashes and underscores' }
    if (Get-SmbShare -Name $shareName -ErrorAction SilentlyContinue) { throw "This PC already shares a folder named $shareName. Run this again with -Name and another name" }
    $state = [ordered]@{ folder = $folder; name = $shareName; password = $password }
    Save-State $state
    $secure = ConvertTo-SecureString $password -AsPlainText -Force
    if (Get-LocalUser -Name $Account -ErrorAction SilentlyContinue) {
        Set-LocalUser -Name $Account -Password $secure
    } else {
        $state.userCreated = $true
        Save-State $state
        New-LocalUser -Name $Account -Password $secure -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires -Description 'Reads the games shared for HTPC Suite' | Out-Null
    }
    if (-not (Get-ItemProperty -Path $HiddenUsers -Name $Account -ErrorAction SilentlyContinue)) {
        $state.hidden = $true
        Save-State $state
        New-Item -Path $HiddenUsers -Force | Out-Null
        New-ItemProperty -Path $HiddenUsers -Name $Account -Value 0 -PropertyType DWord -Force | Out-Null
    }
    foreach ($sub in ($Consoles + $Writable)) { New-Item -ItemType Directory -Force -Path (Join-Path $folder $sub) | Out-Null }
    $state.acl = $true
    Save-State $state
    $who = "$env:COMPUTERNAME\$Account"
    # The deny keeps games read only on drives where every signed in account may change files
    & icacls.exe $folder /grant "${who}:(OI)(CI)RX" /deny "${who}:(OI)(CI)(W,D,DC)" /C /Q | Out-Null
    if ($LASTEXITCODE) { throw "Couldn't let the share account read $folder" }
    foreach ($sub in $Writable) {
        & icacls.exe (Join-Path $folder $sub) /grant "${who}:(OI)(CI)M" /C /Q | Out-Null
        if ($LASTEXITCODE) { throw "Couldn't let the share account change $sub" }
    }
    $state.share = $shareName
    Save-State $state
    New-SmbShare -Name $shareName -Path $folder -ChangeAccess $who | Out-Null
    $state.firewall = $true
    Save-State $state
    $addresses = @('LocalSubnet', '100.64.0.0/10', 'fd7a:115c:a1e0::/48')
    New-NetFirewallRule -Name $RuleName -DisplayName 'HTPC share (SMB in)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 445 -RemoteAddress $addresses -Profile Any | Out-Null
    $state.done = $true
    Save-State $state
}

function Get-TailscaleName {
    if (-not (Test-Path -LiteralPath $Tailscale)) { return '' }
    try { $status = (& $Tailscale status --json) -join "`n" | ConvertFrom-Json } catch { return '' }
    if ($status.BackendState -ne 'Running') { return '' }
    return ($status.Self.DNSName -split '\.')[0]
}

function Confirm-Step($question) {
    return (Read-Host "$question [Y/n]").Trim().ToLower() -in @('', 'y', 'yes')
}

function Set-Tailscale {
    if (-not (Test-Path -LiteralPath $Tailscale) -and (Confirm-Step 'Install Tailscale so the other PCs can reach this one away from home?')) {
        & winget.exe install --id Tailscale.Tailscale -e --silent --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE) { Write-Warning "Couldn't install Tailscale. Get it from https://tailscale.com/download and run this again" }
    }
    if ((Test-Path -LiteralPath $Tailscale) -and -not (Get-TailscaleName) -and (Confirm-Step 'Sign in to Tailscale now?')) {
        & $Tailscale up
    }
    return Get-TailscaleName
}

function Get-LanAddress {
    $route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -First 1
    if (-not $route) { return '' }
    $address = Get-NetIPAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($address) { return $address.IPAddress }
    return ''
}

function Get-SetupText($pc, $server, $lan, $shareName, $user, $password, $folder) {
    $other = ''
    if ($lan -and $lan -ne $server) { $other = " (on the home network also $lan)" }
    return @"
HTPC Suite game share

The games folder $folder on $pc is shared as $shareName. Keep this file private, since it holds the password the other PCs use for the share.

On each PC that plays from it:
1. Install HTPC Suite from https://github.com/jsphgei-dot/htpc-suite
2. Install Tailscale from https://tailscale.com/download and sign in with the same account as $pc. You can skip this when every PC stays on the same home network.
3. In HTPC Suite, turn on Shared ROM folder, select Use a share file, choose htpc-share.zip and enter its password.

To type the details in instead:
Server: $server$other
Share name: $shareName
User name: $user
Password: $password

Put games in the console folders, like 3DS ROMs and NDS ROMs. The other PCs can only read the games, and can change only the Saves and HTPC Suite folders, where the suite keeps saves and its own files.
Keep $pc awake while people play, since a sleeping PC can't start new games.
To stop sharing, run share-setup again with -Undo.
"@
}

try {
    $old = Read-State
    if ($Undo) {
        if (-not $old) {
            Write-Host 'This PC has no game share from share-setup, so there is nothing to undo.'
            return
        }
        Undo-Share $old
        Write-Host 'The share is off and its settings are back as they were. The folders it made and Tailscale stay.'
        return
    }
    if (-not $Folder -and $old) { $Folder = $old.folder }
    if (-not $Folder) { $Folder = Read-Host 'Folder that holds your games' }
    $Folder = (Resolve-Path -LiteralPath $Folder.Trim().Trim('"')).ProviderPath
    if (-not $Name -and $old) { $Name = $old.name }
    if (-not $Name) { $Name = 'ROMs' }
    $password = if ($old -and $old.password) { $old.password } else { New-SharePassword }
    try {
        # A finished share of the same folder stays as it is and only gets a new zip
        if (-not ($old -and $old.done -and $old.folder -eq $Folder -and $old.name -eq $Name)) {
            Undo-Share $old
            Set-Share $Folder $Name $password
        }
    } catch {
        Undo-Share (Read-State)
        throw
    }
    $pc = $env:COMPUTERNAME
    $tailscaleName = Set-Tailscale
    $lan = Get-LanAddress
    $server = if ($tailscaleName) { $tailscaleName } elseif ($lan) { $lan } else { $pc }
    $user = "$pc\$Account"
    $details = [ordered]@{ format = 'htpc-share 1'; server = $server; share = $Name; username = $user; password = $password }
    $unlock = New-ZipPassword
    $out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'htpc-share.zip'
    $utf8 = New-Object Text.UTF8Encoding $false
    $names = [string[]]@('htpc-share.json', 'HTPC share setup.txt')
    $text = (Get-SetupText $pc $server $lan $Name $user $password $Folder) -replace "`r?`n", "`r`n"
    $contents = [byte[][]]@($utf8.GetBytes(($details | ConvertTo-Json)), $utf8.GetBytes($text))
    [HtpcShareZip]::Write($out, $unlock, $names, $contents)
} catch {
    Write-Host "Couldn't share the folder: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
Write-Host ''
Write-Host "$Folder is shared as \\$server\$Name"
Write-Host "The details for the other PCs are in $out"
Write-Host "Its password is $unlock"
Write-Host "Carry it over on a USB stick or with Tailscale's file sending, and delete it once every PC is set up."
if (-not $tailscaleName) { Write-Host "Tailscale isn't signed in, so only PCs on this home network can reach the share. Run this again after signing in." }
Write-Host "Keep $pc awake while people play, since a sleeping PC can't start new games."

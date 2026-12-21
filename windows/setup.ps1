# Installs HTPC Suite from the signed build CI publishes, with no Git or GitHub sign in, and passes any install.ps1
# option through. Run from a normal PowerShell as powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = 'Stop'
$Share = Join-Path $env:LOCALAPPDATA 'htpc-suite'
$Own = Join-Path $Share 'source'
$Builds = if ($env:HTPC_SUITE_BUILDS) { $env:HTPC_SUITE_BUILDS } else { 'https://github.com/jsphgei-dot/htpc-suite/releases' }
# The CI release key in shared\suite\release-signers, which a unit test keeps the same
$Signer = 'htpc-ci-release ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICKMgeLnma7TXLAINOKEBnQhBiIbuj4uKFA9jdd6vN0b'

New-Item -ItemType Directory -Force -Path $Share | Out-Null
$channelFile = Join-Path $Share 'update-channel'
$channel = if (Test-Path -LiteralPath $channelFile) { (Get-Content -LiteralPath $channelFile -TotalCount 1).Trim() } else { 'stable' }
$from = if ($channel -eq 'nightly') { "$Builds/download/nightly-build" } else { "$Builds/latest/download" }
$work = Join-Path $Share 'downloads\setup'
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $work | Out-Null
try {
    Write-Host "==> Downloading HTPC Suite to $Own"
    $ProgressPreference = 'SilentlyContinue'
    $archive = Join-Path $work 'htpc-suite.tar.gz'
    try {
        Invoke-WebRequest -Uri "$from/htpc-suite.tar.gz" -OutFile $archive -UseBasicParsing -TimeoutSec 300
        Invoke-WebRequest -Uri "$from/htpc-suite.tar.gz.sig" -OutFile "$archive.sig" -UseBasicParsing -TimeoutSec 60
    } catch { throw "Couldn't download HTPC Suite from $from. Check the internet connection and try again" }
    $signers = Join-Path $work 'signers'
    [IO.File]::WriteAllText($signers, "$Signer`n")
    $keygen = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh-keygen.exe'
    if (-not (Test-Path -LiteralPath $keygen)) { throw 'Turn on the OpenSSH Client in Settings, System, Optional features, then run this again' }
    $verify = Start-Process -FilePath $keygen -NoNewWindow -Wait -PassThru -RedirectStandardInput $archive `
        -RedirectStandardOutput (Join-Path $work 'out') -RedirectStandardError (Join-Path $work 'err') `
        -ArgumentList '-Y', 'verify', '-f', "`"$signers`"", '-I', 'htpc-ci-release', '-n', 'htpc-suite', '-s', "`"$archive.sig`""
    if ($verify.ExitCode) { throw "The HTPC Suite download isn't signed by its release key, so nothing was installed" }
    $new = "$Own.new"
    Remove-Item -LiteralPath $new -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Path $new | Out-Null
    & tar.exe -xzf $archive -C $new
    if ($LASTEXITCODE) { throw "Couldn't unpack the HTPC Suite download" }
    Remove-Item -LiteralPath "$Own.old" -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $Own) { Move-Item -LiteralPath $Own -Destination "$Own.old" }
    Move-Item -LiteralPath $new -Destination $Own
    Remove-Item -LiteralPath "$Own.old" -Recurse -Force -ErrorAction SilentlyContinue
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
& (Join-Path $Own 'windows\install.ps1') @args

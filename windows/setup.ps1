# Installs HTPC Suite from its public repo with no Git or GitHub sign in, and passes any install.ps1 option through
# Run from a normal PowerShell as powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = 'Stop'
$Share = Join-Path $env:LOCALAPPDATA 'htpc-suite'
$Clone = Join-Path $Share 'source'
$Url = if ($env:HTPC_SUITE_GIT) { $env:HTPC_SUITE_GIT } else { 'https://github.com/jsphgei-dot/htpc-suite.git' }
$MinGitUrl = 'https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip'
$MinGitHash = 'e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28'
$MinGit = Join-Path $Share 'programs\mingit'

New-Item -ItemType Directory -Force -Path $Share | Out-Null
$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git) {
    $git = Join-Path $MinGit 'cmd\git.exe'
    if (-not (Test-Path -LiteralPath $git)) {
        Write-Host '==> Downloading MinGit for the suite to update itself with'
        $zip = Join-Path $Share 'mingit.zip'
        Invoke-WebRequest -Uri $MinGitUrl -OutFile $zip -UseBasicParsing -TimeoutSec 120
        if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $MinGitHash) {
            Remove-Item -LiteralPath $zip
            throw "The MinGit download doesn't match its release, so nothing was installed. Try again later"
        }
        Remove-Item -LiteralPath "$MinGit.new" -Recurse -Force -ErrorAction SilentlyContinue
        Expand-Archive -LiteralPath $zip -DestinationPath "$MinGit.new"
        Remove-Item -LiteralPath $zip
        Remove-Item -LiteralPath $MinGit -Recurse -Force -ErrorAction SilentlyContinue
        Move-Item -LiteralPath "$MinGit.new" -Destination $MinGit
    }
}

$env:GIT_TERMINAL_PROMPT = '0'
if (Test-Path -LiteralPath (Join-Path $Clone '.git')) {
    Write-Host "==> Updating the suite's own copy of HTPC Suite"
    & $git -C $Clone pull --quiet --ff-only
    if ($LASTEXITCODE) { Write-Warning "Couldn't update $Clone, so it installs as it is and the tray app will try again later" }
} else {
    Write-Host "==> Downloading HTPC Suite to $Clone"
    $channel = Join-Path $Share 'update-channel'
    $branch = if (Test-Path -LiteralPath $channel) { (Get-Content -LiteralPath $channel -TotalCount 1).Trim() } else { 'stable' }
    & $git clone --quiet --branch $branch $Url $Clone
    if ($LASTEXITCODE) { throw "Couldn't download HTPC Suite from $Url. Check the internet connection and try again" }
}
& (Join-Path $Clone 'windows\install.ps1') @args

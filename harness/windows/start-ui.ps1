# Launch ArcNave General Harness (Sandboxed WSL2 Server + ArcNave UI)
$ErrorActionPreference = "Stop"
$WorkspaceWin = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "ArcNave-Workspace"
if (-not (Test-Path $WorkspaceWin)) {
    New-Item -ItemType Directory -Path $WorkspaceWin -Force | Out-Null
}

function Get-UbuntuDistro {
    $raw = & wsl.exe -l -q 2>$null
    $distros = $raw | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ -ne "" }
    foreach ($d in $distros) {
        if ($d -match "^Ubuntu") { return $d }
    }
    if ($distros.Count -gt 0) { return $distros[0] }
    return $null
}

$distro = Get-UbuntuDistro
if (-not $distro) {
    Write-Host "ERROR: WSL2 Ubuntu not found. Please run Install-ArcNave-Windows.bat first." -ForegroundColor Red
    exit 1
}

$winPathEscaped = $WorkspaceWin.Replace("\", "\\")
$wslWorkspace = (& wsl.exe -d $distro -- wslpath -u "$winPathEscaped").Trim()

Write-Host "Starting ArcNave General Harness inside WSL2 ($distro)..." -ForegroundColor Cyan
Write-Host "Workspace folder: $WorkspaceWin" -ForegroundColor Cyan

$launchScript = @'
set -euo pipefail
WS_DIR="$1"
export PATH="$HOME/.opencode/bin:$HOME/.local/bin:$PATH"
if [[ -f "$HOME/.config/opencode/env.sh" ]]; then
  source "$HOME/.config/opencode/env.sh"
fi
cd "$WS_DIR"
opencode service start >/dev/null
opencode pair
'@ -replace "`r`n", "`n"

$pairOutput = & wsl.exe -d $distro -- bash -lc $launchScript _ $wslWorkspace 2>&1
$pairText = ($pairOutput | Out-String)
Write-Host $pairText

$urlMatch = [regex]::Match($pairText, "https?://127\.0\.0\.1:[0-9]+/auth/connect/[^\s]+")
if (-not $urlMatch.Success) {
    $urlMatch = [regex]::Match($pairText, "https?://127\.0\.0\.1:[0-9]+[^\s]*")
}

# Default port 4096 (same as harness/sandbox/run-server.sh and the deploy/windows launchers);
# ARCNAVE_PORT (preferred) or OPENCODE_PORT overrides it.
$port = 4096
foreach ($candidate in @($env:ARCNAVE_PORT, $env:OPENCODE_PORT)) {
    if ($candidate -match '^[0-9]+$') { $port = [int]$candidate; break }
}
$serverUrl = "http://127.0.0.1:$port"
if ($urlMatch.Success) {
    $serverUrl = ([uri]$urlMatch.Value).GetLeftPart([System.UriPartial]::Authority)
}

# Prefer the native Cyber-Arc desktop app when it is installed: beside this harness folder
# (unified installer layout {app}\harness\windows) or in the default per-user install folder.
$nativeExe = $null
$exeCandidates = @(
    (Join-Path $PSScriptRoot "..\..\CyberArc.exe"),
    (Join-Path $PSScriptRoot "..\CyberArc.exe")
)
if ($env:LOCALAPPDATA) {
    $exeCandidates += (Join-Path $env:LOCALAPPDATA "Programs\Cyber-Arc\CyberArc.exe")
}
foreach ($candidate in $exeCandidates) {
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $nativeExe = (Resolve-Path -LiteralPath $candidate).Path
        break
    }
}

if ($nativeExe) {
    Write-Host "Opening the native Cyber-Arc desktop app ($nativeExe)..." -ForegroundColor Green
    Write-Host "Server: $serverUrl" -ForegroundColor Yellow
    if ($urlMatch.Success) {
        Write-Host "If Cyber-Arc asks you to sign in, paste this one-time connection link: $($urlMatch.Value)" -ForegroundColor Yellow
    }
    $env:ARCNAVE_REMOTE_FILES = "1"
    Start-Process -FilePath $nativeExe -WorkingDirectory (Split-Path -Parent $nativeExe) -ArgumentList @(
        "--server", $serverUrl,
        "--color-theme", "arcnave",
        "--scheme", "light",
        "--tab-layout", "vertical",
        "--ui-font", '"Curious Sans"'
    )
} elseif ($urlMatch.Success) {
    $uiUrl = $urlMatch.Value
    Write-Host "CyberArc.exe is not installed next to this harness; opening the Web UI in your browser instead..." -ForegroundColor Green
    Write-Host "URL: $uiUrl" -ForegroundColor Yellow
    Start-Process $uiUrl
} else {
    Write-Host "Server started. CyberArc.exe is not installed; open $serverUrl in your browser." -ForegroundColor Yellow
    Start-Process $serverUrl
}

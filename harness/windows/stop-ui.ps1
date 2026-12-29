# Cleanly stop the sandboxed ArcNave background server inside WSL2
$raw = & wsl.exe -l -q 2>$null
$distros = $raw | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ -ne "" }
$distro = $null
foreach ($d in $distros) {
    if ($d -match "^Ubuntu") { $distro = $d; break }
}
if (-not $distro -and $distros.Count -gt 0) { $distro = $distros[0] }

if ($distro) {
    Write-Host "Stopping ArcNave server inside WSL2 ($distro)..." -ForegroundColor Cyan
    & wsl.exe -d $distro -- bash -lc 'export PATH="$HOME/.opencode/bin:$HOME/.local/bin:$PATH"; opencode service stop'
    Write-Host "ArcNave server stopped." -ForegroundColor Green
} else {
    Write-Host "No WSL2 distro found." -ForegroundColor Yellow
}

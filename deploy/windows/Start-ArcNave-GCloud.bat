@echo off
setlocal EnableExtensions
title ArcNave Desktop — GCloud Connect

set "APP_DIR=%~dp0"
set "VM_NAME=arcnave-gpu"
set "VM_ZONE=europe-north1-b"
set "VM_PROJECT=project-fd533b92-291e-41b8-a13"
set "LOCAL_PORT=4096"
set "REMOTE_PORT=4096"

:: Optional overrides via arcnave-gcloud.env next to this script (KEY=VALUE lines)
if exist "%APP_DIR%arcnave-gcloud.env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%APP_DIR%arcnave-gcloud.env") do (
        if not "%%A"=="" set "%%A=%%B"
    )
)

echo ============================================================
echo   ArcNave Desktop — Connecting to GCloud VM (%VM_NAME%)
echo ============================================================
echo.

where gcloud >nul 2>&1
if errorlevel 1 (
    echo [!] Google Cloud CLI (gcloud) not found in PATH.
    echo     Install Google Cloud CLI, or use Start-ArcNave-LAN.bat for
    echo     on-prem / non-GCloud Linux GPU servers.
    pause
    exit /b 1
)

echo [1/2] Opening resilient IAP SSH tunnel (keepalive + auto-reconnect)...
echo       127.0.0.1:%LOCAL_PORT% -^> %VM_NAME%:%REMOTE_PORT%
start "ArcNave GCloud Tunnel (keep open — auto-reconnects)" cmd /k ^
  "title ArcNave GCloud Tunnel (%VM_NAME%) & for /l %%n in (1,0,2) do (echo [%TIME%] Connecting to %VM_NAME% via IAP... & gcloud compute ssh %VM_NAME% --zone=%VM_ZONE% --project=%VM_PROJECT% --tunnel-through-iap -- -N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o TCPKeepAlive=yes -L %LOCAL_PORT%:127.0.0.1:%REMOTE_PORT% & echo [%TIME%] Tunnel disconnected — reconnecting in 3s... & timeout /t 3 /nobreak >nul)"

echo       Waiting for ArcNave sandboxed server on http://127.0.0.1:%LOCAL_PORT% ...
powershell -NoProfile -Command ^
  "$ok = $false; for ($i=0; $i -lt 35; $i++) { try { $t = New-Object System.Net.Sockets.TcpClient('127.0.0.1', %LOCAL_PORT%); $t.Close(); $ok = $true; break } catch {}; Start-Sleep -Seconds 1 }; if (-not $ok) { exit 1 }"

if errorlevel 1 (
    echo.
    echo [!] Could not reach ArcNave server on port %LOCAL_PORT%.
    echo     Make sure %VM_NAME% is RUNNING and start-arcnave-vm.sh is running on the VM.
    echo     Launching ArcNave Desktop anyway so you can retry from Settings ^> Servers...
)

echo [2/2] Launching ArcNave Desktop (remote file uploads enabled)...
set "ARCNAVE_REMOTE_FILES=1"
start "" "%APP_DIR%ArcNave.exe" --server http://127.0.0.1:%LOCAL_PORT% --color-theme arcnave --scheme light --tab-layout vertical --ui-font "Curious Sans"
exit /b 0

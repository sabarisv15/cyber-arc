@echo off
setlocal EnableExtensions
title ArcNave Desktop — On-Prem / LAN Server Connect

set "APP_DIR=%~dp0"
set "ARCNAVE_SERVER_URL="
set "SSH_TARGET="
set "LOCAL_PORT=4096"
set "REMOTE_PORT=4096"

:: Optional config file next to this script (arcnave-lan.env):
::   Either direct HTTPS/LAN URL:
::     ARCNAVE_SERVER_URL=https://arcnave.local
::   Or SSH tunnel to a Linux GPU server on your LAN:
::     SSH_TARGET=arcnave@192.168.1.50
::     LOCAL_PORT=4096
::     REMOTE_PORT=4096
if exist "%APP_DIR%arcnave-lan.env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%APP_DIR%arcnave-lan.env") do (
        if not "%%A"=="" set "%%A=%%B"
    )
)

echo ============================================================
echo   ArcNave Desktop — On-Prem / LAN Linux GPU Server Connect
echo ============================================================
echo.

if not "%ARCNAVE_SERVER_URL%"=="" goto :launch_direct

if "%SSH_TARGET%"=="" (
    echo Choose connection mode:
    echo   [1] SSH Tunnel to Linux GPU Server (recommended, no public ports)
    echo   [2] Direct HTTPS/HTTP Server URL (e.g. https://192.168.1.50)
    set /p "MODE=Enter 1 or 2 [default: 1]: "
    if "%MODE%"=="2" (
        set /p "ARCNAVE_SERVER_URL=Enter ArcNave server URL: "
        goto :launch_direct
    )
    set /p "SSH_TARGET=Enter SSH target (example: user@192.168.1.50): "
)

if "%SSH_TARGET%"=="" (
    echo [!] No SSH target provided. Exiting.
    pause
    exit /b 1
)

where ssh >nul 2>&1
if errorlevel 1 (
    echo [!] Windows OpenSSH client (ssh.exe) not found in PATH.
    pause
    exit /b 1
)

echo [1/2] Opening resilient SSH tunnel (keepalive + auto-reconnect)...
echo       127.0.0.1:%LOCAL_PORT% -^> %SSH_TARGET%:%REMOTE_PORT%
start "ArcNave LAN Tunnel (keep open — auto-reconnects)" cmd /k ^
  "title ArcNave LAN Tunnel (%SSH_TARGET%) & for /l %%n in (1,0,2) do (echo [%TIME%] Connecting to %SSH_TARGET%... & ssh -N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o TCPKeepAlive=yes -L %LOCAL_PORT%:127.0.0.1:%REMOTE_PORT% %SSH_TARGET% & echo [%TIME%] Tunnel disconnected — reconnecting in 3s... & timeout /t 3 /nobreak >nul)"

echo       Waiting for ArcNave server on http://127.0.0.1:%LOCAL_PORT% ...
powershell -NoProfile -Command ^
  "$ok = $false; for ($i=0; $i -lt 30; $i++) { try { $t = New-Object System.Net.Sockets.TcpClient('127.0.0.1', %LOCAL_PORT%); $t.Close(); $ok = $true; break } catch {}; Start-Sleep -Seconds 1 }; if (-not $ok) { exit 1 }"

set "ARCNAVE_SERVER_URL=http://127.0.0.1:%LOCAL_PORT%"

:launch_direct
echo [2/2] Launching ArcNave Desktop (%ARCNAVE_SERVER_URL%)...
set "ARCNAVE_REMOTE_FILES=1"
start "" "%APP_DIR%ArcNave.exe" --server "%ARCNAVE_SERVER_URL%" --color-theme arcnave --scheme light --tab-layout vertical --ui-font "Curious Sans"
exit /b 0

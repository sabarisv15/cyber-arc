@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem ============================================================================
rem  Cyber-Arc Desktop - On-Prem / LAN Linux GPU server connect
rem
rem  Either a direct server URL, or an auto-reconnecting OpenSSH tunnel.
rem  Optional settings file next to this script: arcnave-lan.env
rem      ARCNAVE_SERVER_URL=https://arcnave.example.lan
rem    or
rem      SSH_TARGET=user@192.168.1.50
rem      LOCAL_PORT=4096
rem      REMOTE_PORT=4096
rem  Default local port 4096; override with ARCNAVE_PORT (preferred) or
rem  OPENCODE_PORT, or LOCAL_PORT in arcnave-lan.env.
rem
rem  Note: this file avoids parenthesised blocks and literal exclamation marks
rem  on purpose (both are fragile in cmd.exe); keep it that way when editing.
rem ============================================================================

rem Internal re-entry: the tunnel window runs this same script with :tunnel.
if "%~1"==":tunnel" goto :tunnel

title Cyber-Arc Desktop - On-Prem / LAN Server Connect

set "APP_DIR=%~dp0"
set "ARCNAVE_SERVER_URL="
set "SSH_TARGET="
set "MODE="
set "LOCAL_PORT=4096"
set "REMOTE_PORT=4096"
if defined OPENCODE_PORT set "LOCAL_PORT=%OPENCODE_PORT%"
if defined ARCNAVE_PORT set "LOCAL_PORT=%ARCNAVE_PORT%"

if not exist "%APP_DIR%arcnave-lan.env" goto :settings_loaded
for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%APP_DIR%arcnave-lan.env") do call :apply_setting "%%A" "%%B"
:settings_loaded

echo ============================================================
echo   Cyber-Arc Desktop - On-Prem / LAN Linux GPU Server Connect
echo ============================================================
echo.

if not exist "%APP_DIR%CyberArc.exe" goto :missing_app

set "PORT_BAD="
for /f "delims=0123456789" %%P in ("!LOCAL_PORT!!REMOTE_PORT!") do set "PORT_BAD=%%P"
if defined PORT_BAD goto :bad_port
if not defined LOCAL_PORT goto :bad_port
if not defined REMOTE_PORT goto :bad_port

if defined ARCNAVE_SERVER_URL goto :launch_direct
if defined SSH_TARGET goto :have_target

echo Choose connection mode:
echo   [1] SSH tunnel to a Linux GPU server - recommended, no public ports
echo   [2] Direct HTTPS/HTTP server URL - example: https://192.168.1.50
set /p "MODE=Enter 1 or 2 [default: 1]: "
if "!MODE!"=="2" goto :ask_url
set /p "SSH_TARGET=Enter SSH target, example user@192.168.1.50: "
goto :have_target

:ask_url
set /p "ARCNAVE_SERVER_URL=Enter the Cyber-Arc server URL: "
if not defined ARCNAVE_SERVER_URL goto :no_url
goto :launch_direct

:have_target
if not defined SSH_TARGET goto :no_target
if "!SSH_TARGET:~0,1!"=="-" goto :bad_target
set "TARGET_BAD="
for /f "delims=ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789@._:-" %%P in ("!SSH_TARGET!") do set "TARGET_BAD=%%P"
if defined TARGET_BAD goto :bad_target

where ssh >nul 2>&1
if errorlevel 1 goto :no_ssh

echo [1/2] Opening SSH tunnel with keepalive and auto-reconnect...
echo       127.0.0.1:%LOCAL_PORT% -^> %SSH_TARGET%:%REMOTE_PORT%
start "Cyber-Arc LAN Tunnel - keep open, reconnects automatically" cmd /k call "%~f0" :tunnel

echo       Waiting for the Cyber-Arc server on http://127.0.0.1:%LOCAL_PORT% ...
powershell -NoProfile -Command "$ok = $false; for ($i = 0; $i -lt 30; $i++) { try { $t = New-Object System.Net.Sockets.TcpClient('127.0.0.1', %LOCAL_PORT%); $t.Close(); $ok = $true; break } catch { Start-Sleep -Seconds 1 } }; if (-not $ok) { exit 1 }"
if errorlevel 1 goto :tunnel_not_ready
goto :tunnel_ready

:tunnel_not_ready
echo.
echo [WARN] Nothing is answering on port %LOCAL_PORT% yet.
echo        Check the tunnel window, and that the server is running on %SSH_TARGET%.
echo        Opening Cyber-Arc anyway so you can retry from Settings - Servers.

:tunnel_ready
set "ARCNAVE_SERVER_URL=http://127.0.0.1:%LOCAL_PORT%"

:launch_direct
set "URL_OK="
if /i "!ARCNAVE_SERVER_URL:~0,7!"=="http://" set "URL_OK=1"
if /i "!ARCNAVE_SERVER_URL:~0,8!"=="https://" set "URL_OK=1"
if not defined URL_OK goto :bad_url
if not "!ARCNAVE_SERVER_URL!"=="!ARCNAVE_SERVER_URL: =!" goto :bad_url

echo [2/2] Launching Cyber-Arc Desktop - !ARCNAVE_SERVER_URL!
set "ARCNAVE_REMOTE_FILES=1"
start "" "%APP_DIR%CyberArc.exe" --server "!ARCNAVE_SERVER_URL!" --color-theme arcnave --scheme light --tab-layout vertical --ui-font "Curious Sans"
exit /b 0

rem ---------------------------------------------------------------------------
rem  Tunnel window: reconnect forever. Settings arrive through the environment.
rem ---------------------------------------------------------------------------
:tunnel
title Cyber-Arc LAN Tunnel - %SSH_TARGET%
:tunnel_loop
echo [!TIME!] Connecting to %SSH_TARGET% ...
ssh -N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o TCPKeepAlive=yes -L %LOCAL_PORT%:127.0.0.1:%REMOTE_PORT% %SSH_TARGET%
echo [!TIME!] Tunnel disconnected - reconnecting in 3 seconds. Close this window to stop.
timeout /t 3 /nobreak >nul
goto :tunnel_loop

rem ---------------------------------------------------------------------------
rem  Only known keys are accepted from arcnave-lan.env.
rem ---------------------------------------------------------------------------
:apply_setting
if /i "%~1"=="ARCNAVE_SERVER_URL" set "ARCNAVE_SERVER_URL=%~2"
if /i "%~1"=="SSH_TARGET" set "SSH_TARGET=%~2"
if /i "%~1"=="LOCAL_PORT" set "LOCAL_PORT=%~2"
if /i "%~1"=="REMOTE_PORT" set "REMOTE_PORT=%~2"
exit /b 0

:missing_app
echo [ERROR] CyberArc.exe was not found next to this script.
echo         Folder: "%APP_DIR%"
goto :fail
:bad_port
echo [ERROR] LOCAL_PORT and REMOTE_PORT must be numbers.
echo         Check ARCNAVE_PORT / OPENCODE_PORT and arcnave-lan.env.
goto :fail
:no_target
echo [ERROR] No SSH target was provided.
goto :fail
:bad_target
echo [ERROR] The SSH target may only contain letters, digits and @ . _ : -
echo         Example: user@192.168.1.50
goto :fail
:no_ssh
echo [ERROR] The Windows OpenSSH client, ssh.exe, was not found in PATH.
echo         Install it from Settings - Apps - Optional features - OpenSSH Client.
goto :fail
:no_url
echo [ERROR] No server URL was provided.
goto :fail
:bad_url
echo [ERROR] The server URL must start with http:// or https:// and contain no spaces.
goto :fail
:fail
pause
exit /b 1

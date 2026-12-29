@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem ============================================================================
rem  Cyber-Arc Desktop - Google Cloud GPU VM connect (IAP SSH tunnel)
rem
rem  No project, zone or VM name is built in. Provide your own values in a
rem  settings file next to this script (copy arcnave-gcloud.env.example to
rem  arcnave-gcloud.env), or type them when asked:
rem      VM_PROJECT=your-gcp-project-id
rem      VM_ZONE=your-vm-zone
rem      VM_NAME=your-vm-name
rem      LOCAL_PORT=4096
rem      REMOTE_PORT=4096
rem  Default local port 4096; override with ARCNAVE_PORT (preferred) or
rem  OPENCODE_PORT, or LOCAL_PORT in arcnave-gcloud.env.
rem
rem  Note: this file avoids parenthesised blocks and literal exclamation marks
rem  on purpose (both are fragile in cmd.exe); keep it that way when editing.
rem ============================================================================

rem Internal re-entry: the tunnel window runs this same script with :tunnel.
if "%~1"==":tunnel" goto :tunnel

title Cyber-Arc Desktop - GCloud Connect

set "APP_DIR=%~dp0"
set "VM_PROJECT="
set "VM_ZONE="
set "VM_NAME="
set "LOCAL_PORT=4096"
set "REMOTE_PORT=4096"
if defined OPENCODE_PORT set "LOCAL_PORT=%OPENCODE_PORT%"
if defined ARCNAVE_PORT set "LOCAL_PORT=%ARCNAVE_PORT%"

if not exist "%APP_DIR%arcnave-gcloud.env" goto :settings_loaded
for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%APP_DIR%arcnave-gcloud.env") do call :apply_setting "%%A" "%%B"
:settings_loaded

rem Placeholders from the example file count as "not set".
if /i "!VM_PROJECT!"=="your-gcp-project-id" set "VM_PROJECT="
if /i "!VM_ZONE!"=="your-vm-zone" set "VM_ZONE="
if /i "!VM_NAME!"=="your-vm-name" set "VM_NAME="

echo ============================================================
echo   Cyber-Arc Desktop - Connecting to a GCloud GPU VM
echo ============================================================
echo.

if not exist "%APP_DIR%CyberArc.exe" goto :missing_app

where gcloud >nul 2>&1
if errorlevel 1 goto :no_gcloud

if not defined VM_PROJECT set /p "VM_PROJECT=Google Cloud project ID: "
if not defined VM_ZONE set /p "VM_ZONE=VM zone, example us-central1-a: "
if not defined VM_NAME set /p "VM_NAME=VM instance name: "
if not defined VM_PROJECT goto :missing_settings
if not defined VM_ZONE goto :missing_settings
if not defined VM_NAME goto :missing_settings
if /i "!VM_PROJECT!"=="your-gcp-project-id" goto :missing_settings

set "VALUE_BAD="
for /f "delims=abcdefghijklmnopqrstuvwxyz0123456789-.:" %%P in ("!VM_PROJECT!!VM_ZONE!!VM_NAME!") do set "VALUE_BAD=%%P"
if defined VALUE_BAD goto :bad_settings
if "!VM_PROJECT:~0,1!"=="-" goto :bad_settings
if "!VM_ZONE:~0,1!"=="-" goto :bad_settings
if "!VM_NAME:~0,1!"=="-" goto :bad_settings

set "PORT_BAD="
for /f "delims=0123456789" %%P in ("!LOCAL_PORT!!REMOTE_PORT!") do set "PORT_BAD=%%P"
if defined PORT_BAD goto :bad_port
if not defined LOCAL_PORT goto :bad_port
if not defined REMOTE_PORT goto :bad_port

echo [1/2] Opening IAP SSH tunnel with keepalive and auto-reconnect...
echo       127.0.0.1:%LOCAL_PORT% -^> %VM_NAME%:%REMOTE_PORT%  [project %VM_PROJECT%, zone %VM_ZONE%]
start "Cyber-Arc GCloud Tunnel - keep open, reconnects automatically" cmd /k call "%~f0" :tunnel

echo       Waiting for the Cyber-Arc server on http://127.0.0.1:%LOCAL_PORT% ...
powershell -NoProfile -Command "$ok = $false; for ($i = 0; $i -lt 35; $i++) { try { $t = New-Object System.Net.Sockets.TcpClient('127.0.0.1', %LOCAL_PORT%); $t.Close(); $ok = $true; break } catch { Start-Sleep -Seconds 1 } }; if (-not $ok) { exit 1 }"
if errorlevel 1 goto :tunnel_not_ready
goto :launch

:tunnel_not_ready
echo.
echo [WARN] Nothing is answering on port %LOCAL_PORT% yet.
echo        Make sure %VM_NAME% is RUNNING and start-arcnave-vm.sh is running on the VM.
echo        Opening Cyber-Arc anyway so you can retry from Settings - Servers.

:launch
echo [2/2] Launching Cyber-Arc Desktop with remote file uploads enabled...
set "ARCNAVE_REMOTE_FILES=1"
start "" "%APP_DIR%CyberArc.exe" --server http://127.0.0.1:%LOCAL_PORT% --color-theme arcnave --scheme light --tab-layout vertical --ui-font "Curious Sans"
exit /b 0

rem ---------------------------------------------------------------------------
rem  Tunnel window: reconnect forever. Settings arrive through the environment.
rem ---------------------------------------------------------------------------
:tunnel
title Cyber-Arc GCloud Tunnel - %VM_NAME%
:tunnel_loop
echo [!TIME!] Connecting to %VM_NAME% through IAP ...
call gcloud compute ssh %VM_NAME% --zone=%VM_ZONE% --project=%VM_PROJECT% --tunnel-through-iap -- -N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o TCPKeepAlive=yes -L %LOCAL_PORT%:127.0.0.1:%REMOTE_PORT%
echo [!TIME!] Tunnel disconnected - reconnecting in 3 seconds. Close this window to stop.
timeout /t 3 /nobreak >nul
goto :tunnel_loop

rem ---------------------------------------------------------------------------
rem  Only known keys are accepted from arcnave-gcloud.env.
rem ---------------------------------------------------------------------------
:apply_setting
if /i "%~1"=="VM_PROJECT" set "VM_PROJECT=%~2"
if /i "%~1"=="VM_ZONE" set "VM_ZONE=%~2"
if /i "%~1"=="VM_NAME" set "VM_NAME=%~2"
if /i "%~1"=="LOCAL_PORT" set "LOCAL_PORT=%~2"
if /i "%~1"=="REMOTE_PORT" set "REMOTE_PORT=%~2"
exit /b 0

:missing_app
echo [ERROR] CyberArc.exe was not found next to this script.
echo         Folder: "%APP_DIR%"
goto :fail
:no_gcloud
echo [ERROR] The Google Cloud CLI, gcloud, was not found in PATH.
echo         Install it from https://cloud.google.com/sdk/docs/install or use
echo         Start-ArcNave-LAN.bat for on-prem / non-GCloud Linux GPU servers.
goto :fail
:missing_settings
echo [ERROR] The project ID, zone and VM name are all required.
echo         Copy arcnave-gcloud.env.example to arcnave-gcloud.env next to this
echo         script and replace your-gcp-project-id, your-vm-zone and your-vm-name.
goto :fail
:bad_settings
echo [ERROR] Project, zone and VM name may only contain lowercase letters,
echo         digits, hyphens, dots and colons.
goto :fail
:bad_port
echo [ERROR] LOCAL_PORT and REMOTE_PORT must be numbers.
echo         Check ARCNAVE_PORT / OPENCODE_PORT and arcnave-gcloud.env.
goto :fail
:fail
pause
exit /b 1

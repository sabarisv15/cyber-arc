@echo off
setlocal EnableExtensions
title Cyber-Arc Desktop - Local Server

rem Opens Cyber-Arc against a server that is already listening on this PC.
rem Default port 4096 (the same default as harness\sandbox\run-server.sh,
rem Start-ArcNave-LAN.bat and Start-ArcNave-GCloud.bat). Override with the
rem ARCNAVE_PORT (preferred) or OPENCODE_PORT environment variable.

set "APP_DIR=%~dp0"
set "LOCAL_PORT=4096"
if defined OPENCODE_PORT set "LOCAL_PORT=%OPENCODE_PORT%"
if defined ARCNAVE_PORT set "LOCAL_PORT=%ARCNAVE_PORT%"

set "PORT_BAD="
for /f "delims=0123456789" %%P in ("%LOCAL_PORT%") do set "PORT_BAD=%%P"
if defined PORT_BAD goto :bad_port

if not exist "%APP_DIR%CyberArc.exe" goto :missing_app

set "ARCNAVE_REMOTE_FILES=1"
start "" "%APP_DIR%CyberArc.exe" --server http://127.0.0.1:%LOCAL_PORT% --color-theme arcnave --scheme light --tab-layout vertical --ui-font "Curious Sans"
exit /b 0

:bad_port
echo [ERROR] The port must be a number. Check ARCNAVE_PORT / OPENCODE_PORT.
pause
exit /b 1

:missing_app
echo [ERROR] CyberArc.exe was not found next to this script.
echo         Folder: "%APP_DIR%"
pause
exit /b 1

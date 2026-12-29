@echo off
setlocal
title ArcNave - Stopping Server
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\stop-ui.ps1"
pause

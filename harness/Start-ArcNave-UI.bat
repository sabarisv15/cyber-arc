@echo off
setlocal
title ArcNave - Starting Sandboxed UI
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\start-ui.ps1"
if errorlevel 1 pause

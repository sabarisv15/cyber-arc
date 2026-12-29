@echo off
setlocal
title ArcNave General Harness - Windows One-Click Installer
echo Launching ArcNave Windows Installer...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\install-windows.ps1" %*
echo.
pause

@echo off
setlocal
title Build Cyber-Arc Windows Desktop
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build-ArcNave-Desktop.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo [ERROR] The build failed with exit code %RC%.
pause
exit /b %RC%

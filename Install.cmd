@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" -InstallPython %*
set RC=%ERRORLEVEL%
pause
exit /b %RC%

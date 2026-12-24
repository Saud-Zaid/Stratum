@echo off
rem setup.cmd - Windows entry: runs setup.ps1 (installs .venv from uv.lock and stamps the lock hash).
rem Cleared so that Windows PowerShell builds its own: under PowerShell 7 it would inherit that one's modules and fail.
setlocal
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
exit /b %ERRORLEVEL%

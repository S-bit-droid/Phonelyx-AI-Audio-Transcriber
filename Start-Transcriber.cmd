@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Transcriber.ps1" %*
pause

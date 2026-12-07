@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0capture_iq.ps1" %*

@echo off
setlocal
cd /d "%~dp0sdrline"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0sdrline\check_bladerf.ps1"
if errorlevel 1 goto device_failed

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0sdrline\build.ps1"
if errorlevel 1 goto build_failed

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0sdrline\clear_swap.ps1"
if errorlevel 1 goto cleanup_failed

"%~dp0sdrline\build\capture_iq.exe" %*
set "capture_exit_code=%errorlevel%"
if not "%capture_exit_code%"=="0" pause
exit /b %capture_exit_code%

:device_failed
pause
exit /b 1

:cleanup_failed
echo Cannot clear swap. Capture was not started.
pause
exit /b 1

:build_failed
echo Build failed. Capture was not started.
pause
exit /b 1

@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0check_bladerf.ps1"
if errorlevel 1 goto failed
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1"
if errorlevel 1 goto failed
if not exist ".venv\Scripts\python.exe" (
    python -m venv --system-site-packages .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import numpy, scipy" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" "%~dp0nf_calibration_iq.py"
if errorlevel 1 goto failed
exit /b 0

:failed
echo Calibration failed. Previous calibration was not replaced.
pause
exit /b 1

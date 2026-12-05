@echo off
cd /d "%~dp0sdrline"
if not exist ".venv\Scripts\python.exe" (
    python -m venv --system-site-packages .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import numpy, scipy, matplotlib" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" view_iq.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo Failed to install dependencies or open the IQ viewer.
pause
exit /b 1

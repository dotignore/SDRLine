@echo off
setlocal
rem This .bat lives in the repo root; the project files live in the sdrline subfolder.
set "APP=%~dp0sdrline"
rem nf_calibration_iq.py imports the "sdrline" package, so the repo root (the
rem parent of the sdrline folder) must be on the import path.
set "PYTHONPATH=%~dp0"
cd /d "%APP%"
chcp 65001 >nul

rem ============================================================================
rem  HARDWARE SETUP FOR NOISE-FLOOR CALIBRATION
rem ----------------------------------------------------------------------------
rem  Before running: screw a 50-ohm SMA terminator onto the RX connector that
rem  is actually used, and remove the antenna from it.
rem    rx_channel_index = 0  (capture_iq.json)  -> connector RX1
rem    rx_channel_index = 1                     -> connector RX2
rem  The 50-ohm load gives the receiver a pure noise floor with no signal,
rem  which is what gets measured and stored as the calibration reference.
rem ============================================================================

rem ============================================================================
rem  LOGGING
rem ----------------------------------------------------------------------------
rem  Everything (each bat step, the full capture_iq.exe output of every pass,
rem  every python block and full tracebacks) is written to logs\nf_calibration.log.
rem  The old log is DELETED here at start; NFCAL_APPEND=1 tells the python step to
rem  append to this freshly-cleared file instead of truncating it again.
rem ============================================================================
set "LOG=%APP%\logs\nf_calibration.log"
set "STEP=%TEMP%\nfcal_step_%RANDOM%%RANDOM%.txt"
if not exist "%APP%\logs" mkdir "%APP%\logs"
if exist "%LOG%" del /q "%LOG%"
>  "%LOG%" echo === nf_calibration_iq.bat  %DATE% %TIME% ===
set "NFCAL_APPEND=1"

rem --- Step 1: bladeRF present? ---
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%APP%\check_bladerf.ps1" > "%STEP%" 2>&1
set "RC=%errorlevel%"
type "%STEP%"
>> "%LOG%" echo --- STEP bladeRF check (rc=%RC%) ---
type "%STEP%" >> "%LOG%"
if not "%RC%"=="0" goto failed

rem --- Step 2: build capture_iq.exe ---
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%APP%\build.ps1" > "%STEP%" 2>&1
set "RC=%errorlevel%"
type "%STEP%"
>> "%LOG%" echo --- STEP build (rc=%RC%) ---
type "%STEP%" >> "%LOG%"
if not "%RC%"=="0" goto failed

rem --- Step 3: python venv ---
if not exist ".venv\Scripts\python.exe" (
    python -m venv --system-site-packages .venv > "%STEP%" 2>&1
    type "%STEP%"
    >> "%LOG%" echo --- STEP create venv ---
    type "%STEP%" >> "%LOG%"
    if not exist ".venv\Scripts\python.exe" goto failed
)

rem --- Step 4: numpy/scipy present? ---
".venv\Scripts\python.exe" -c "import numpy, scipy" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt > "%STEP%" 2>&1
    type "%STEP%"
    >> "%LOG%" echo --- STEP pip install -r requirements.txt ---
    type "%STEP%" >> "%LOG%"
)

rem --- Step 5: calibration (python logs every block + full capture output itself) ---
>> "%LOG%" echo --- STEP nf_calibration_iq.py ---
".venv\Scripts\python.exe" "%APP%\nf_calibration_iq.py"
set "RC=%errorlevel%"
if exist "%STEP%" del /q "%STEP%"
if not "%RC%"=="0" goto failed
echo Full log: "%LOG%"
exit /b 0

:failed
if exist "%STEP%" del /q "%STEP%"
echo Calibration failed. Previous calibration was not replaced.
echo Full log: "%LOG%"
pause
exit /b 1

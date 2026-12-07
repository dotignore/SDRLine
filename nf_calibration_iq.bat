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
rem  STEP-BY-STEP RUN PROCEDURE (debug one instruction at a time)
rem ----------------------------------------------------------------------------
rem  To run instructions one by one, temporarily put the stub "goto :stub"
rem  right AFTER the step you want (after its "if errorlevel 1 ..." line).
rem  The stub halts execution at that point without touching the rest.
rem  Step checked -> move "goto :stub" down to the next step.
rem  When everything is verified -> remove "goto :stub" completely.
rem
rem  Step order and where to put the stub:
rem    Step 1  check_bladerf.ps1      -> goto :stub after line 1 (bladeRF check)
rem    Step 2  build.ps1             -> goto :stub after line 2 (build)
rem    Step 3  python -m venv .venv  -> goto :stub after the .venv creation block
rem    Step 4  pip install -r ...    -> goto :stub after the numpy/scipy install block
rem    Step 5  nf_calibration_iq.py  -> goto :stub after the calibration run line
rem
rem  Example to check only Step 1:
rem      powershell.exe ... check_bladerf.ps1
rem      if errorlevel 1 goto failed
rem      goto :stub              ^<-- temporary stub, the rest will not run
rem ============================================================================

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%APP%\check_bladerf.ps1"
if errorlevel 1 goto failed
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%APP%\build.ps1"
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
".venv\Scripts\python.exe" "%APP%\nf_calibration_iq.py"
if errorlevel 1 goto failed
exit /b 0

:stub
echo [STUB] Stopped at stub. Previous steps completed.
pause
exit /b 0

:failed
echo Calibration failed. Previous calibration was not replaced.
pause
exit /b 1

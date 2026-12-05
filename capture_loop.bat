@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0sdrline"

rem Непрерывное сканирование: проход за проходом, каждый добавляет новый спектр.
rem swap НЕ очищается (в отличие от capture_iq.bat), чтобы проходы накапливались
rem для наложения/max-hold в просмотрщике. Остановка: Ctrl+C.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0sdrline\check_bladerf.ps1"
if errorlevel 1 ( echo [stop] bladeRF ne nayden. & pause & exit /b 1 )

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0sdrline\build.ps1"
if errorlevel 1 ( echo [stop] sborka ne udalas. & pause & exit /b 1 )

rem Python dlya sliyaniya prohodov v odin accumulation.npz.
if exist "%~dp0sdrline\.venv\Scripts\python.exe" (
    set "PY=%~dp0sdrline\.venv\Scripts\python.exe"
) else (
    set "PY=python"
)

echo.
echo =========================================================
echo  Nepreryvnoe skanirovanie. Kazhdyy prohod vlivaetsya v
echo  odin fayl metadata\accumulation.npz (max-hold), a ego
echo  sobstvennye fayly udalyayutsya. Ostanovka: Ctrl+C.
echo =========================================================
set /a pass=0

:loop
set /a pass+=1
echo.
echo --- Prohod !pass!  %date% %time% ---
"%~dp0sdrline\build\capture_iq.exe" %*
set "code=!errorlevel!"
if not "!code!"=="0" (
    echo [prohod !pass!] oshibka zahvata, kod !code!. Povtor cherez 2 s...
    timeout /t 2 /nobreak >nul
)
rem Vlit novyy prohod v accumulation.npz i udalit lishnie fayly.
"%PY%" "%~dp0sdrline\accumulate.py"
goto loop

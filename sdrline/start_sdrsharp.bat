@echo off
setlocal
set "SDRSHARP=%USERPROFILE%\Downloads\sdrsharp-x64"
if not exist "%SDRSHARP%\Start-SDRSharp.bat" (
  echo SDR# launcher not found: %SDRSHARP%\Start-SDRSharp.bat
  pause
  exit /b 1
)
call "%SDRSHARP%\Start-SDRSharp.bat"
endlocal

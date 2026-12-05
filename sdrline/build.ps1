$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force build | Out-Null
if (Get-Command cl.exe -ErrorAction SilentlyContinue) {
    & cl.exe /nologo /W4 /O2 /utf-8 /Ilib /Ilib/json capture_iq.c lib/json/cJSON.c /Febuild\capture_iq.exe /Fobuild\ /link lib\bladeRF.lib
} elseif (Test-Path tools\compiler\ziglang\zig.exe) {
    & tools\compiler\ziglang\zig.exe cc -std=c11 -Wall -Wextra -Werror -O2 -Ilib -Ilib/json capture_iq.c lib/json/cJSON.c lib\bladeRF.lib -o build\capture_iq.exe
} else {
    throw 'Use an x64 Native Tools Command Prompt (MSVC), or install ziglang: python -m pip install --target tools/compiler ziglang'
}
if ($LASTEXITCODE -ne 0) { throw "Compilation failed: $LASTEXITCODE" }
Copy-Item lib\bladeRF.dll build -Force
Copy-Item lib\usb-fast\libusb-1.0.dll build -Force
Write-Host 'Built build\capture_iq.exe'



[CmdletBinding()]
param([string]$SdrSharpDirectory="$env:USERPROFILE\Downloads\sdrsharp-x64")
$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if(Get-Process -Name 'SDRSharp*' -ErrorAction SilentlyContinue){throw 'Close SDR# before installing.'}
$app=(Resolve-Path -LiteralPath $SdrSharpDirectory).Path
$hostExe=Join-Path $app 'SDRSharp.dotnet8.exe'
if((Get-FileHash -LiteralPath $hostExe).Hash -ne '4FA94D895EAE710C86709122206E0153F2A43D797F0E6F16BBD861AF3E92DBD8'){throw 'Requires the tested SDR# 1921 x64 .NET 8 executable.'}
$dotnet=Join-Path $repo 'tools\dotnet-sdk\dotnet.exe'
$sdk=Join-Path $repo 'tools\sdrsharp-sdk'
$out=Join-Path $repo 'build\sdrsharp-plugin'
& $dotnet build (Join-Path $PSScriptRoot 'SDRSharp.BladeRF.csproj') -c Release "-p:SdrSharpSdk=$sdk" -o $out
if($LASTEXITCODE){throw 'Build failed'}
$dest=Join-Path $app 'Plugins\BladeRF'
$native=Join-Path $dest 'native'
New-Item -ItemType Directory -Force $native|Out-Null
Copy-Item -LiteralPath (Join-Path $out 'SDRSharp.BladeRF.dll') -Destination $dest
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'LICENSE.registration.txt') -Destination $dest
# Patch only the dependency name in the installed copy, preserving PE offsets.
$bytes=[IO.File]::ReadAllBytes((Join-Path $repo 'lib\bladeRF.dll'))
$old=[Text.Encoding]::ASCII.GetBytes("libusb-1.0.dll`0")
$new=[Text.Encoding]::ASCII.GetBytes("brusb-1.0.dll`0`0")
$matchesFound=0
for($i=0;$i -le $bytes.Length-$old.Length;$i++){
    if($bytes[$i] -ne $old[0]){continue}
    $same=$true
    for($j=1;$j -lt $old.Length;$j++){if($bytes[$i+$j] -ne $old[$j]){$same=$false;break}}
    if($same){[Array]::Copy($new,0,$bytes,$i,$new.Length);$matchesFound++}
}
if($matchesFound -ne 1){throw "Unexpected native import count: $matchesFound"}
[IO.File]::WriteAllBytes((Join-Path $native 'bladeRF.dll'),$bytes)
Copy-Item -LiteralPath (Join-Path $repo 'lib\libusb-1.0.dll') -Destination (Join-Path $native 'brusb-1.0.dll')
Copy-Item -LiteralPath (Join-Path $repo 'lib\licenses') -Destination $native -Recurse -Force
Write-Host "Installed: $dest"
Write-Host 'Start Start-SDRSharp.bat and select bladeRF 2.0 in Source.'

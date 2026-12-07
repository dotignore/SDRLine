$root = Split-Path $PSScriptRoot -Parent
$sdrline = $PSScriptRoot

& "$sdrline\check_bladerf.ps1"
if ($LASTEXITCODE -ne 0) { Write-Host "[stop] bladeRF not found."; pause; exit 1 }

& "$sdrline\build.ps1"
if ($LASTEXITCODE -ne 0) { Write-Host "[stop] Build failed."; pause; exit 1 }

$py = if (Test-Path "$sdrline\.venv\Scripts\python.exe") { "$sdrline\.venv\Scripts\python.exe" } else { "python" }

Write-Host ""
Write-Host "========================================================="
Write-Host " Continuous scan. Each pass merged into accumulation.npz."
Write-Host " Stop: Ctrl+C."
Write-Host "========================================================="

$pass = 0
try {
    while ($true) {
        $pass++
        Write-Host ""
        Write-Host "--- Pass $pass  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ---"
        & "$sdrline\build\capture_iq.exe" @args
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[pass $pass] capture error $LASTEXITCODE. Retry in 2 s..."
            Start-Sleep -Seconds 2
        }
        Start-Process -FilePath $py -ArgumentList "`"$sdrline\accumulate.py`"" -NoNewWindow
    }
} finally {
    Write-Host ""
    Write-Host "Stopped after $pass passes."
}

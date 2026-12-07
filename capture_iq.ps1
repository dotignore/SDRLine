$sdrline = Join-Path $PSScriptRoot "sdrline"

& "$sdrline\check_bladerf.ps1"
if ($LASTEXITCODE -ne 0) { Write-Host "[stop] bladeRF not found."; exit 1 }

& "$sdrline\build.ps1"
if ($LASTEXITCODE -ne 0) { Write-Host "[stop] Build failed."; exit 1 }

$py = if (Test-Path "$sdrline\.venv\Scripts\python.exe") { "$sdrline\.venv\Scripts\python.exe" } else { "python" }

Write-Host ""
Write-Host "========================================================="
Write-Host " Continuous scan. Device opens and calibrates once, then"
Write-Host " sweeps back-to-back. Each sweep merged into"
Write-Host " accumulation.npz in the background. Stop: Ctrl+C."
Write-Host "========================================================="

# Background merge: every few seconds pull completed sweeps into accumulation.npz.
$merge = Start-Job -ArgumentList $py, "$sdrline\accumulate.py" -ScriptBlock {
    param($py, $script)
    while ($true) {
        & $py $script | Out-Null
        Start-Sleep -Seconds 6
    }
}

# Reuse the gain found last time so startup skips the ~7 s HEADROOM search.
# Delete metadata\last_gain.txt to force a fresh calibration.
# Re-read on every (re)start so a restart picks up the gain the last run found.
$gainFile = "$sdrline\metadata\last_gain.txt"
function Get-GainArgs {
    if (Test-Path $gainFile) {
        $g = (Get-Content $gainFile -First 1).Trim()
        if ($g -match '^-?\d+$') { return @("--fixed-gain", $g) }
    }
    return @()
}

# Auto-restart: a USB/NIOS II failure makes the .exe exit non-zero. Relaunch it
# (a fresh process + bladerf_open is the cleanest recovery from a wedged device).
# Ctrl+C reaches PowerShell too, so it breaks the loop and stops cleanly below.
$run = 0
$fails = 0
try {
    while ($true) {
        $run++
        if ($run -gt 1) {
            Write-Host ""
            Write-Host "--- Restart #$($run - 1)  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ---"
        }
        $started = Get-Date
        & "$sdrline\build\capture_iq.exe" --repeat @(Get-GainArgs) @args
        $code = $LASTEXITCODE
        if ($code -eq 0) { break }   # clean finish (--limit, or Ctrl+C after a full sweep)

        # Reset the backoff after a run that actually did work; escalate only on
        # rapid back-to-back failures (truly stuck device/driver).
        if (((Get-Date) - $started).TotalSeconds -ge 30) { $fails = 0 }
        $fails++
        $wait = [Math]::Min(60, 5 * $fails)
        Write-Host "[capture exited $code] device/USB failure. Auto-restart in $wait s... (Ctrl+C to stop)"
        Start-Sleep -Seconds $wait
    }
} finally {
    Stop-Job $merge -ErrorAction SilentlyContinue
    Remove-Job $merge -Force -ErrorAction SilentlyContinue
    # Final merge so the last completed sweep is folded in.
    & $py "$sdrline\accumulate.py" | Out-Null
    Write-Host ""
    Write-Host "Stopped."
}

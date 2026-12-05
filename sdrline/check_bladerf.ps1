$ErrorActionPreference = 'Stop'

function Show-DeviceError {
    param([string[]]$Lines)
    $width = ($Lines | Measure-Object -Property Length -Maximum).Maximum + 4
    Write-Host ''
    Write-Host ('=' * $width) -ForegroundColor Red
    foreach ($line in $Lines) {
        Write-Host ('! ' + $line.PadRight($width - 4) + ' !') -ForegroundColor Red
    }
    Write-Host ('=' * $width) -ForegroundColor Red
    Write-Host ''
}

try {
    $cli = Join-Path $PSScriptRoot 'tools\vendor\app\x64\bladeRF-cli.exe'
    if (-not (Test-Path -LiteralPath $cli)) {
        throw 'bladeRF-cli.exe is missing. Restore tools\vendor\app\x64.'
    }
    $settings = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'capture_iq.json') -Raw | ConvertFrom-Json
    $cliArgs = @()
    if ($settings.device_identifier) {
        $cliArgs += @('-d', [string]$settings.device_identifier)
    }
    # Open the receiver rather than only enumerate USB devices. The CLI closes
    # its handle on exit, before capture_iq.exe starts.
    $cliArgs += @('-e', 'info')
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $details = & $cli @cliArgs 2>&1
    $deviceExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($deviceExitCode -ne 0) {
        Show-DeviceError @(
            'bladeRF is not connected or cannot be opened.',
            'Check USB cable, USB 3.0 port and device power.',
            'Close SDRSharp and other receiver applications.',
            'Build and capture were not started.'
        )
        exit 1
    }
    Write-Host 'bladeRF check OK.' -ForegroundColor Green
    exit 0
} catch {
    Show-DeviceError @('bladeRF check failed.', $_.Exception.Message, 'Build and capture were not started.')
    exit 1
}

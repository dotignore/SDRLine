$ErrorActionPreference = 'Stop'
try {
    $workspacePath = (Resolve-Path -LiteralPath $PSScriptRoot).ProviderPath
    $swapPath = [System.IO.Path]::GetFullPath((Join-Path $workspacePath 'swap'))
    if ([System.IO.Path]::GetDirectoryName($swapPath) -ne $workspacePath -or
        [System.IO.Path]::GetFileName($swapPath) -ne 'swap') {
        throw 'Refusing to clear a path outside the workspace swap directory.'
    }
    if (Test-Path -LiteralPath $swapPath) {
        $swapItem = Get-Item -LiteralPath $swapPath -Force
        if (-not $swapItem.PSIsContainer -or
            ($swapItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw 'swap must be a regular directory, not a link.'
        }
        Get-ChildItem -LiteralPath $swapPath -Force | ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction Stop
        }
    } else {
        New-Item -ItemType Directory -Path $swapPath | Out-Null
    }
    Write-Host 'swap cleared.'
    exit 0
} catch {
    Write-Host ('Cannot clear swap: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}

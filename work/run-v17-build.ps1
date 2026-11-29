$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $workspace
$env:PYTHONIOENCODING = 'utf-8'
$statusPath = Join-Path $PSScriptRoot 'build-v17-status.json'
$buildLog = Join-Path $PSScriptRoot 'build-v17.log'
$started = Get-Date -Format o
$exitCode = 1
try {
    & (Join-Path $workspace 'build.ps1') *> $buildLog
    $exitCode = 0
} catch {
    $_ | Out-String | Add-Content -LiteralPath $buildLog -Encoding utf8
} finally {
    @{ pid = $PID; started = $started; finished = (Get-Date -Format o); exit_code = $exitCode } |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding utf8
}
exit $exitCode

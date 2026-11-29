param([ValidateSet('all','remaining','ui-resume','capacity')][string]$Mode = 'all', [int]$BuildPid = 0, [int]$UiResumeFrom = 0)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $workspace
$env:PYTHONIOENCODING = 'utf-8'
$python = Join-Path $workspace '.venv\Scripts\python.exe'
$node = 'C:\Users\legion\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe'
$candidate = Join-Path $PSScriptRoot 'candidate\AIClientWorkbench.exe'
$ready = Join-Path $PSScriptRoot 'v17-exe-release-20261111-ready.json'
$data = Join-Path $PSScriptRoot 'v17-exe-release-20261111-data'
if ($Mode -eq 'ui-resume') { $ready = Join-Path $PSScriptRoot 'v17-exe-resume-20261111-ready.json' }
$started = Get-Date -Format o
$exitCode = 1
$stage = 'build-evidence'
$exeHash = ''

function Invoke-Verification([string]$Name, [string]$Program, [string[]]$Arguments) {
    $script:stage = $Name
    & $Program @Arguments *> (Join-Path $PSScriptRoot ($Name + '-v17.log'))
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}

try {
    if ($BuildPid) {
        $stage = 'waiting-for-build'
        $buildWrapper = Join-Path $PSScriptRoot 'run-v17-build.ps1'
        $builder = Get-CimInstance Win32_Process -Filter "ProcessId = $BuildPid"
        if ($builder) {
            if (!$builder.CommandLine -or !$builder.CommandLine.Contains($buildWrapper)) { throw 'Unexpected build process identity.' }
            $buildProcess = Get-Process -Id $BuildPid -ErrorAction SilentlyContinue
            if ($buildProcess) { $buildProcess.WaitForExit() }
        }
        $buildStatus = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'build-v17-status.json') | ConvertFrom-Json
        if ($buildStatus.pid -ne $BuildPid -or $buildStatus.exit_code -ne 0) { throw 'The matching build did not finish successfully.' }
    }
    $stage = 'build-evidence'
    $build = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'build-candidate.json') | ConvertFrom-Json
    $checks = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'test-results.json') | ConvertFrom-Json
    $exeHash = (Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash
    if ($build.version -ne '0.17.0' -or $build.exe_sha256 -ne $exeHash -or !$checks.passed -or $build.source_sha256 -ne $checks.source_sha256) {
        throw 'The candidate and source test evidence do not match.'
    }

    if ($Mode -eq 'all') {
        Invoke-Verification 'frozen-parser' $python @('work/file_parsing_v17.py')
        Invoke-Verification 'windows-backup' $python @('work/windows_backup_v17.py','--exe','--candidate')
    }
    if ($Mode -in @('all','remaining')) {
        Invoke-Verification 'dependency' $python @('work/dependency_audit_v17.py','--release','--candidate')
    }

    if ($Mode -ne 'capacity') {
        $stage = 'ui-start'
        if (Test-Path -LiteralPath $ready) { throw 'The isolated UI ready file already exists.' }
        if ($Mode -eq 'ui-resume') {
            $prior = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'ui-release-v17-results.json') | ConvertFrom-Json
            if (!(Test-Path -LiteralPath $data -PathType Container) -or $UiResumeFrom -lt 1 -or $prior.exe_sha256 -ne $exeHash -or
                $prior.results.Count -lt $UiResumeFrom -or @($prior.results | Select-Object -First $UiResumeFrom | Where-Object { !$_.passed }).Count) {
                throw 'The isolated UI data and passing prefix are required to resume.'
            }
        } elseif (Test-Path -LiteralPath $data) { throw 'The isolated UI fixture already exists.' }
        try {
            $fixture = Start-Process -FilePath $candidate -ArgumentList @('--headless','--data-dir',('"'+$data+'"'),'--ready-file',('"'+$ready+'"')) -WorkingDirectory $workspace -WindowStyle Hidden -PassThru
            $deadline = (Get-Date).AddSeconds(30)
            while (!(Test-Path -LiteralPath $ready) -and (Get-Date) -lt $deadline) {
                if ($fixture.HasExited) { throw 'The isolated EXE exited before becoming ready.' }
                Start-Sleep -Milliseconds 200
            }
            if (!(Test-Path -LiteralPath $ready)) { throw 'The isolated EXE did not become ready.' }
            $env:READY_FILE = Split-Path -Leaf $ready
            $env:DATA_DIR = Split-Path -Leaf $data
            $env:EXE_PATH = $candidate
            $env:UI_REPORT = 'ui-release-v17-results.json'
            Remove-Item Env:UI_RESUME_FROM -ErrorAction SilentlyContinue
            if ($Mode -eq 'ui-resume') { $env:UI_RESUME_FROM = [string]$UiResumeFrom }
            Invoke-Verification 'ui-release' $node @('work/verify_release_ui_v17.cjs')
        } finally {
            $owned = Get-CimInstance Win32_Process -Filter "Name = 'AIClientWorkbench.exe'" | Where-Object {
                $_.ExecutablePath -ieq $candidate -and $_.CommandLine -and $_.CommandLine.Contains($data) -and
                    $_.CommandLine.Contains($ready) -and $_.CommandLine.Contains('--headless')
            }
            foreach ($process in $owned) {
                if (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue) {
                    try { Stop-Process -Id $process.ProcessId -ErrorAction Stop }
                    catch { if (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue) { throw } }
                }
            }
            foreach ($path in @($ready, ($ready + '.mfa-cookie-cache.json'))) {
                if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
            }
        }
    }

    Invoke-Verification 'capacity-suite' $python @('work/verify_capacity_v17.py','--resume')
    $stage = 'complete'
    $exitCode = 0
} catch {
    $_ | Out-String | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'gates-v17-error.log') -Encoding utf8
} finally {
    @{ pid=$PID; stage=$stage; started=$started; finished=(Get-Date -Format o); exit_code=$exitCode; exe_sha256=$exeHash } |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'gates-v17-status.json') -Encoding utf8
}
exit $exitCode

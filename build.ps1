$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) { py -3.12 -m venv .venv }
& './.venv/Scripts/python.exe' -m pip install --only-binary=:all: --no-deps --require-hashes -r requirements-bootstrap.txt
if ($LASTEXITCODE -ne 0) { throw 'Pinned bootstrap installation failed' }
& './.venv/Scripts/python.exe' -m pip install --only-binary=:all: --require-hashes -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Build dependency installation failed' }
& './.venv/Scripts/python.exe' './work/lock_dependencies.py' --check
if ($LASTEXITCODE -ne 0) { throw 'Build dependency lock verification failed' }
& './.venv/Scripts/python.exe' './tests/run_checks.py'
if ($LASTEXITCODE -ne 0) { throw 'Tests failed; build stopped' }
$testedSource = (Get-Content -Raw -LiteralPath './work/test-results.json' | ConvertFrom-Json).source_sha256
$webAssets = Join-Path $PSScriptRoot 'app/web'
& './.venv/Scripts/python.exe' -m PyInstaller --noconfirm --onefile --windowed --name AIClientWorkbench --distpath work/candidate --workpath work/build --specpath work --add-data "${webAssets}:app/web" launcher.py
if ($LASTEXITCODE -ne 0) { throw 'EXE build failed' }
& './.venv/Scripts/python.exe' './work/build_candidate.py' --tested-source $testedSource
if ($LASTEXITCODE -ne 0) { throw 'Candidate evidence binding failed' }
Get-FileHash -LiteralPath './work/candidate/AIClientWorkbench.exe' -Algorithm SHA256 | Format-List

# Makes "dist\Slippi Clips.exe". The first time, it also sets up .venv.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) {
    python -m venv .venv
    .venv\Scripts\python -m pip install --quiet pyinstaller
}
.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --log-level ERROR --name 'Slippi Clips' src\app.py
if ($LASTEXITCODE) { throw 'The build failed. Is the app open?' }
'Built dist\Slippi Clips.exe'

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPath = Join-Path $repoRoot ".venv"
$pythonCommand = Get-Command python -ErrorAction Stop
$pythonExe = $pythonCommand.Source
$venvPython = Join-Path $venvPath "Scripts\python.exe"

& $pythonExe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "Python 3.9 or newer is required."
}

& $pythonExe -m venv $venvPath
if ($LASTEXITCODE -ne 0) {
    throw "Could not create the virtual environment at $venvPath."
}

& $venvPython -m pip install --editable $repoRoot
if ($LASTEXITCODE -ne 0) {
    throw "Could not install book-to-skill into the local virtual environment."
}

& (Join-Path $venvPath "Scripts\book-to-skill.exe") --version
if ($LASTEXITCODE -ne 0) {
    throw "The book-to-skill command did not run successfully."
}

Write-Host ""
Write-Host "Installation complete. Activate the environment with:"
Write-Host "  .\.venv\Scripts\Activate.ps1"
Write-Host "Then run: book-to-skill --help"

<#
.SYNOPSIS
    Run the idempotent Google Health / Fitbit Takeout ETL importer over data/takeouts/.
#>
param(
    [string]$InputDir = "",
    [string]$DbPath = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment Python not found at $PythonExe. Run: python -m venv .venv && .\.venv\Scripts\pip install -e .[dev]"
}

if (-not $InputDir) {
    $InputDir = Join-Path $ProjectRoot "data\takeouts"
}
if (-not $DbPath) {
    $DbPath = Join-Path $ProjectRoot "data\coach.db"
}

$ArgsList = @("-m", "src.etl.import_takeout", "--input", $InputDir, "--db", $DbPath)
if ($DryRun) {
    $ArgsList += "--dry-run"
}

Push-Location $ProjectRoot
try {
    & $PythonExe @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "ETL import failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

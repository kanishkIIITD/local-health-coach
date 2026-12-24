<#
.SYNOPSIS
    Create a timestamped, WAL-safe online backup of data/coach.db using SQLite's backup API.
#>
param(
    [string]$DbPath = "",
    [string]$BackupDir = "",
    [int]$KeepLast = 30
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $DbPath) {
    $DbPath = Join-Path $ProjectRoot "data\coach.db"
}
if (-not $BackupDir) {
    $BackupDir = Join-Path $ProjectRoot "data\backups"
}

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

if (-not (Test-Path $DbPath)) {
    throw "Database not found at: $DbPath"
}

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$DestPath = Join-Path $BackupDir "coach-$Stamp.db"

$PyScript = @"
import sqlite3, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path)
dst = sqlite3.connect(dst_path)
try:
    with dst:
        src.backup(dst)
finally:
    dst.close()
    src.close()
print(f"Backup created: {dst_path}")
"@

& $PythonExe -c $PyScript $DbPath $DestPath
if ($LASTEXITCODE -ne 0) {
    throw "SQLite online backup failed with exit code $LASTEXITCODE"
}

if ($KeepLast -gt 0) {
    $OldBackups = Get-ChildItem -Path $BackupDir -Filter "coach-*.db" |
        Sort-Object LastWriteTime -Descending |
        Select-Object -Skip $KeepLast
    foreach ($file in $OldBackups) {
        Remove-Item -Path $file.FullName -Force
    }
}

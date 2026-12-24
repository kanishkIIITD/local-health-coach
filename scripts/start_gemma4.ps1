<#
.SYNOPSIS
    Start local llama-server with Gemma 4 26B-A4B (QAT Q4_0) — Primary Coach model.
    Reads LLAMA_SERVER_PATH and GEMMA4_MODEL_PATH from .env (gitignored) or CLI params.
#>
param(
    [string]$LlamaServer = "",
    [string]$ModelPath = "",
    [string]$ListenHost = "127.0.0.1",
    [int]$Port = 8080
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$EnvFile = Join-Path $ProjectRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $k, $v = $line.Split("=", 2)
            $key = $k.Trim()
            $val = $v.Trim().Trim('"').Trim("'")
            if (-not [Environment]::GetEnvironmentVariable($key, "Process")) {
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
            }
        }
    }
}

if (-not $LlamaServer) {
    $LlamaServer = $env:LLAMA_SERVER_PATH
}
if (-not $LlamaServer) {
    $cmd = Get-Command llama-server -ErrorAction SilentlyContinue
    if ($cmd) {
        $LlamaServer = $cmd.Source
    }
}
if (-not $ModelPath) {
    $ModelPath = $env:GEMMA4_MODEL_PATH
}

if (-not $LlamaServer -or -not (Test-Path $LlamaServer)) {
    throw "llama-server.exe not found. Put it on PATH, set LLAMA_SERVER_PATH in .env, or pass -LlamaServer."
}
if (-not $ModelPath -or -not (Test-Path $ModelPath)) {
    throw "Model GGUF not found. Copy .env.example to .env and set GEMMA4_MODEL_PATH, or pass -ModelPath."
}

$ArgsList = @(
    "-m", $ModelPath,
    "--n-cpu-moe", "25",
    "-ngl", "99",
    "--fit", "off",
    "-c", "65536",
    "-fa", "on",
    "-ctk", "q8_0",
    "-ctv", "q8_0",
    "-np", "1",
    "-t", "6",
    "-tb", "12",
    "--prio", "2",
    "--jinja",
    "--alias", "local-coach",
    "--host", $ListenHost,
    "--port", "$Port",
    "--temp", "1.0",
    "--top-p", "0.95",
    "--top-k", "64"
)

Write-Host "Starting Gemma 4 26B-A4B on http://${ListenHost}:${Port}/v1 (alias: local-coach)..." -ForegroundColor Cyan
& $LlamaServer @ArgsList

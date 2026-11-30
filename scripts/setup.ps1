param([switch]$SessionOnly)

$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$CacheRoot = Join-Path $ProjectRoot 'cache'
New-Item -ItemType Directory -Force -Path $CacheRoot, (Join-Path $CacheRoot 'pip'), (Join-Path $CacheRoot 'npm'), (Join-Path $CacheRoot 'uv'), (Join-Path $CacheRoot 'huggingface'), (Join-Path $CacheRoot 'temp'), (Join-Path $ProjectRoot 'data/resumes'), (Join-Path $ProjectRoot 'data/jobs'), (Join-Path $ProjectRoot 'data/database'), (Join-Path $ProjectRoot 'data/freehire-auth'), (Join-Path $ProjectRoot 'logs') | Out-Null

$env:PIP_CACHE_DIR = Join-Path $CacheRoot 'pip'
$env:NPM_CONFIG_CACHE = Join-Path $CacheRoot 'npm'
$env:UV_CACHE_DIR = Join-Path $CacheRoot 'uv'
$env:HF_HOME = Join-Path $CacheRoot 'huggingface'
$env:TEMP = Join-Path $CacheRoot 'temp'
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP

$WorkspacePython = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
if (-not $SessionOnly) {
    if (-not (Test-Path -LiteralPath $WorkspacePython)) {
        & py -3.14 -m venv (Join-Path $ProjectRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the project virtual environment.' }
    }
    & $WorkspacePython -m pip install -r (Join-Path $ProjectRoot 'backend/requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the project dependencies.' }
}
Write-Host "Project-local storage configured for this PowerShell session at $ProjectRoot"

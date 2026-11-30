param(
    [ValidateSet('dev','install','backend','frontend','build','test','serve')]
    [string]$Action = 'dev'
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Root
$env:npm_config_cache = Join-Path $Root 'cache/npm'
$env:TEMP = Join-Path $Root 'cache/temp'
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PIP_CACHE_DIR = Join-Path $Root 'cache/pip'
New-Item -ItemType Directory -Force -Path $env:TEMP,$env:npm_config_cache,$env:PIP_CACHE_DIR,(Join-Path $Root 'logs') | Out-Null
$Python = Join-Path $Root '.venv/Scripts/python.exe'
$Backend = @('-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port','8000')
switch ($Action) {
    'install' { & npm.cmd --prefix frontend ci --no-audit --no-fund }
    'build' { & npm.cmd --prefix frontend run build }
    'test' { & npm.cmd --prefix frontend test }
    'backend' { & $Python @Backend }
    'frontend' { & npm.cmd --prefix frontend run dev }
    'serve' {
        if (-not (Test-Path 'frontend/dist/index.html')) { throw 'Build the dashboard before serving it.' }
        & $Python @Backend
    }
    'dev' {
        $BackendProcess = Start-Process -FilePath $Python -ArgumentList $Backend -WorkingDirectory $Root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Root 'logs/jobpilot-backend.stdout.log') -RedirectStandardError (Join-Path $Root 'logs/jobpilot-backend.stderr.log')
        try {
            $Ready = $false
            for ($Attempt = 0; $Attempt -lt 25; $Attempt++) {
                if ($BackendProcess.HasExited) { throw 'The backend stopped. Check logs/jobpilot-backend.stderr.log.' }
                try { $Ready = (Invoke-RestMethod 'http://127.0.0.1:8000/health' -TimeoutSec 1).status -eq 'healthy' } catch {}
                if ($Ready) { break }
                Start-Sleep -Milliseconds 250
            }
            if (-not $Ready) { throw 'The local backend did not become ready.' }
            & npm.cmd --prefix frontend run dev
        } finally {
            if (-not $BackendProcess.HasExited) { Stop-Process -Id $BackendProcess.Id }
        }
    }
}
if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }


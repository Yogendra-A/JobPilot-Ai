@echo off
setlocal
cd /d "%~dp0.."
set "npm_config_cache=%CD%\cache\npm"
set "TEMP=%CD%\cache\temp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "PIP_CACHE_DIR=%CD%\cache\pip"
if not exist "%TEMP%" mkdir "%TEMP%"
if not exist "%npm_config_cache%" mkdir "%npm_config_cache%"
if /i "%~1"=="install" (
    call npm.cmd --prefix frontend ci --no-audit --no-fund
    goto done
)
if /i "%~1"=="build" (
    call npm.cmd --prefix frontend run build
    goto done
)
if /i "%~1"=="test" (
    call npm.cmd --prefix frontend test
    goto done
)
if /i "%~1"=="frontend" (
    call npm.cmd --prefix frontend run dev
    goto done
)
if /i "%~1"=="backend" goto backend
if /i "%~1"=="serve" goto serve
echo Usage: scripts\jobpilot.cmd install ^| build ^| test ^| backend ^| frontend ^| serve
exit /b 2
:serve
if not exist "frontend\dist\index.html" (
    echo Build the dashboard first with scripts\jobpilot.cmd build.
    exit /b 2
)
:backend
set "JOBPILOT_MANAGED_SERVER=1"
".venv\Scripts\python.exe" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
:done
exit /b %errorlevel%


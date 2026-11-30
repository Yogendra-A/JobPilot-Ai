@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo JobPilot Python environment is missing. See docs\USER_GUIDE.md.
    exit /b 1
)
if not exist "cache\temp" mkdir "cache\temp"
set "TEMP=%CD%\cache\temp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "PIP_CACHE_DIR=%CD%\cache\pip"
set "npm_config_cache=%CD%\cache\npm"
".venv\Scripts\python.exe" -m backend.scripts.launcher %*
exit /b %errorlevel%


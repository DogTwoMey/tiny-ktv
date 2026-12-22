@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONNOUSERSITE=1"
if exist "runtime\python\python.exe" goto bundled
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" -s -B -X utf8 -m biliktv.server %*
  exit /b 0
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -s -B -X utf8 -m biliktv.server %*
  exit /b %ERRORLEVEL%
)
echo Python environment not found. Run setup.ps1 or install.cmd first.
pause
exit /b 1
:bundled
set "BILIKTV_BUNDLE_ROOT=%~dp0"
"runtime\python\python.exe" -E -s -B -X utf8 -m biliktv.launcher %*
if "%errorlevel%"=="0" exit /b 0
if "%~1"=="" pause
exit /b 1

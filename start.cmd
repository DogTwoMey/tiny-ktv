@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONNOUSERSITE=1"
if exist "runtime\python\pythonw.exe" (
  set "BILIKTV_BUNDLE_ROOT=%~dp0"
  start "" "runtime\python\pythonw.exe" -s -B -X utf8 -m biliktv.server %*
  exit /b 0
)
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

@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONNOUSERSITE=1"
set "PYTHON=.venv\Scripts\python.exe"
if exist "runtime\python\python.exe" (
  set "BILIKTV_BUNDLE_ROOT=%~dp0"
  set "PYTHON=runtime\python\python.exe"
)
if not exist "%PYTHON%" (
  echo Python environment not found. Run setup.ps1 or install.cmd first.
  pause
  exit /b 1
)
"%PYTHON%" -E -s -B -X utf8 -m biliktv.launcher %*
if "%errorlevel%"=="0" exit /b 0
if "%~1"=="" pause
exit /b 1

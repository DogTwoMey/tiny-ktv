@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run the installer first.
  pause
  exit /b 1
)
set "BILIKTV_START_ROOT=%~dp0"
powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$python = @((Join-Path $env:BILIKTV_START_ROOT '.venv\Scripts\python.exe'), (Join-Path $env:BILIKTV_START_ROOT '.venv\Scripts\pythonw.exe'));" ^
  "$workers = Get-CimInstance Win32_Process -Filter 'Name = ''python.exe'' OR Name = ''pythonw.exe''' | Where-Object { $_.ExecutablePath -in $python -and $_.CommandLine -match '(?:^|\s)-m\s+biliktv\.server(?:\s|$)' };" ^
  "foreach ($worker in $workers) {" ^
  "  $running = Get-Process -Id $worker.ProcessId -ErrorAction SilentlyContinue;" ^
  "  if ($running) {" ^
  "    taskkill.exe /PID $worker.ProcessId /T /F | Out-Null;" ^
  "    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the existing BiliKTV process tree.' };" ^
  "    if (-not $running.WaitForExit(10000)) { throw 'Timed out waiting for BiliKTV to stop.' };" ^
  "  }" ^
  "}"
if errorlevel 1 (
  echo Failed to stop BiliKTV. Please close the existing instance and try again.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m biliktv.server

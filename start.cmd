@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run the installer first.
  pause
  exit /b 1
)
set "BILIKTV_START_ROOT=%~dp0"
set "BILIKTV_LAN_IP="
for /f "delims=" %%I in ('powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$lanIp = Get-NetIPConfiguration | Where-Object { $_.NetAdapter.HardwareInterface -and $_.IPv4DefaultGateway } | Sort-Object { $_.NetIPv4Interface.InterfaceMetric } | ForEach-Object { $_.IPv4Address.IPAddress } | Where-Object { $_ -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' } | Select-Object -First 1;" ^
  "if (-not $lanIp) { throw 'No LAN IPv4 address found on an active physical adapter.' };" ^
  "$python = @((Join-Path $env:BILIKTV_START_ROOT '.venv\Scripts\python.exe'), (Join-Path $env:BILIKTV_START_ROOT '.venv\Scripts\pythonw.exe'));" ^
  "$workers = Get-CimInstance Win32_Process -Filter 'Name = ''python.exe'' OR Name = ''pythonw.exe''' | Where-Object { $_.ExecutablePath -in $python -and $_.CommandLine -match '(?:^|\s)-m\s+biliktv\.server(?:\s|$)' };" ^
  "foreach ($worker in $workers) {" ^
  "  $running = Get-Process -Id $worker.ProcessId -ErrorAction SilentlyContinue;" ^
  "  if ($running) {" ^
  "    taskkill.exe /PID $worker.ProcessId /T /F | Out-Null;" ^
  "    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the existing BiliKTV process tree.' };" ^
  "    if (-not $running.WaitForExit(10000)) { throw 'Timed out waiting for BiliKTV to stop.' };" ^
  "  }" ^
  "};" ^
  "Write-Output $lanIp"') do set "BILIKTV_LAN_IP=%%I"
if not defined BILIKTV_LAN_IP (
  echo Failed to start BiliKTV. See the error above.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m biliktv.server --lan --public-url "http://%BILIKTV_LAN_IP%:8930"

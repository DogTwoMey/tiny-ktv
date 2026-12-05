$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
git submodule update --init vendor/downkyicore
if ($LASTEXITCODE -ne 0) { throw 'Submodule checkout failed' }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw 'Install uv first: https://docs.astral.sh/uv/getting-started/installation/'
}
uv venv --python 3.12 .venv
if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed' }
uv pip sync --python .venv/Scripts/python.exe requirements-win.lock
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
$dotnet = Get-Command dotnet -ErrorAction SilentlyContinue
if (-not (Test-Path .dotnet/dotnet.exe) -and -not $dotnet) {
    Invoke-WebRequest https://dot.net/v1/dotnet-install.ps1 -OutFile dotnet-install.ps1
    & ./dotnet-install.ps1 -Version 10.0.401 -InstallDir "$PSScriptRoot/.dotnet" -NoPath -AzureFeed https://builds.dotnet.microsoft.com/dotnet
}
if (Test-Path .dotnet/dotnet.exe) { $dotnetPath = Join-Path $PSScriptRoot '.dotnet/dotnet.exe' } else { $dotnetPath = $dotnet.Source }
& $dotnetPath publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
if ($LASTEXITCODE -ne 0) { throw 'Bridge build failed' }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw 'Install Node.js 22.12 or later to build the studio client.'
}
npm.cmd --prefix web ci
if ($LASTEXITCODE -ne 0) { throw 'Client dependency installation failed' }
npm.cmd --prefix web run build
if ($LASTEXITCODE -ne 0) { throw 'Client build failed' }
Write-Host 'Ready. Launch start.cmd (or start.cmd --lan for mobile QR jukebox).'

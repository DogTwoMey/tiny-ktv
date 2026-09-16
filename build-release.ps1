param(
    [string]$Version = '',
    [string]$OutputDirectory = '',
    [switch]$QuickVerify
)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run setup.ps1 first on the build machine.' }
$arguments = @((Join-Path $projectRoot 'packaging\build_release.py'))
if ($Version) { $arguments += @('--version', $Version) }
if ($OutputDirectory) { $arguments += @('--output-dir', $OutputDirectory) }
if ($QuickVerify) { $arguments += '--quick-verify' }
& $python @arguments
if ($LASTEXITCODE -ne 0) { throw "Release build failed (exit $LASTEXITCODE). No complete release was published." }

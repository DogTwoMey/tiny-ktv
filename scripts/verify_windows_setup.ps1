param(
    [Parameter(Mandatory)][string]$Assets,
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$TestRoot
)

$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $TestRoot) { throw 'Use a fresh test directory.' }
$root = (New-Item -ItemType Directory -Path $TestRoot).FullName
$install = Join-Path $root '工作室 Studio'
$env:BILIKTV_DATA_DIR = Join-Path $root 'data'
$cache = New-Item -ItemType Directory -Path "$root\data\.models"
$sentinel = Join-Path $cache 'preserve.txt'
Set-Content -LiteralPath $sentinel -Value 'keep' -NoNewline

function Get-StudioAsset([string]$Path, [string]$MediaType) {
    $response = Invoke-WebRequest "http://127.0.0.1:18930$Path" -NoProxy -MaximumRedirection 0 -TimeoutSec 10
    $actual = ([string]$response.Headers['Content-Type']).Split(';')[0]
    if ($response.StatusCode -ne 200 -or !$response.RawContentLength -or $actual -ne $MediaType) {
        throw "Invalid Studio asset $Path ($actual, expected $MediaType)"
    }
    return $response.Content
}

function Invoke-Setup([string]$File, [string]$Log) {
    $p = Start-Process -FilePath $File -WindowStyle Hidden -Wait -PassThru -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', ('/DIR="{0}"' -f $install), ('/LOG="{0}"' -f $Log)
    )
    if ($p.ExitCode) { throw "Setup failed: $($p.ExitCode); see $Log" }
}

$exe = Get-Item -LiteralPath "$Assets\tiny-ktv-Studio-$Version-win-x64-setup.exe"
$runtime = @(Get-ChildItem -LiteralPath $Assets -Filter 'tiny-ktv-runtime-cuda-win-x64-*.7z')
if ($runtime.Count -ne 1 -or @(Get-ChildItem -LiteralPath $Assets -Force).Count -ne 4) {
    throw 'Expected setup, one runtime and both checksums.'
}
foreach ($file in @($exe, $runtime[0])) {
    if ($file.Length -le 0 -or $file.Length -ge 2GB) { throw "Invalid size: $($file.Name)" }
    $digest = (Get-FileHash -LiteralPath $file.FullName).Hash.ToLowerInvariant()
    if ((Get-Content -LiteralPath "$($file.FullName).sha256" -Raw).Trim() -cne "$digest  $($file.Name)") {
        throw "SHA256 mismatch: $($file.Name)"
    }
}
Invoke-Setup $exe.FullName "$root\install.log"
$bundle = (Get-Item "$install\Studio-*").FullName
$uninstall = (Get-Item -LiteralPath "$install\unins000.exe").FullName

$offline = Join-Path $root $exe.Name
Copy-Item -LiteralPath $exe.FullName -Destination $offline
Invoke-Setup $offline "$root\upgrade.log"
if (-not (Select-String -LiteralPath "$root\upgrade.log" -SimpleMatch 'Verified Studio runtime:' -Quiet) -or
    (Select-String -LiteralPath "$root\upgrade.log" -SimpleMatch 'Start extracting archive' -Quiet)) {
    throw 'Upgrade did not reuse the verified runtime.'
}

$env:BILIKTV_BUNDLE_ROOT = $bundle
$python = Join-Path $bundle 'runtime\python\python.exe'
Push-Location -LiteralPath $bundle
try {
    & $python -s -B -X utf8 scripts/verify_studio_runtime.py
    if ($LASTEXITCODE) { throw "Runtime verification failed: $LASTEXITCODE" }
} finally {
    Pop-Location
    $env:BILIKTV_BUNDLE_ROOT = $null
}

$studio = Join-Path $env:BILIKTV_DATA_DIR '.local\studio'
$stdout = Join-Path $root 'launcher.log'
$api = 'http://127.0.0.1:18930/api'
$proc = Start-Process -FilePath $env:ComSpec -WorkingDirectory $install -WindowStyle Hidden -PassThru `
    -ArgumentList '/d','/c','start.cmd','--no-browser','--port','18930' `
    -RedirectStandardOutput $stdout -RedirectStandardError "$root\launcher-error.log"
try {
    $ready = $false
    for ($i = 0; $i -lt 45; $i++) {
        Start-Sleep 1
        if ($proc.HasExited) { throw "start.cmd exited early: $($proc.ExitCode)" }
        if (Select-String -LiteralPath $stdout -Encoding utf8 -SimpleMatch '工作室已就绪 · 本机端口 18930' -Quiet) {
            $ready = $true
            break
        }
    }
    if (-not $ready) { throw 'Launcher did not report readiness on port 18930.' }
    $launch = Get-Content -LiteralPath "$studio\launch.json" -Raw | ConvertFrom-Json
    if ($launch.port -ne 18930) { throw 'Unexpected Studio port.' }
    $mutex = [Threading.Mutex]::OpenExisting('tiny-ktv.Studio.Running')
    $mutex.Dispose()
    Start-Sleep 2
    $health = Invoke-RestMethod "$api/health" -NoProxy -MaximumRedirection 0 -TimeoutSec 5
    if ($proc.HasExited -or $health.status -ne 'ok') { throw 'Studio did not stay ready.' }

    $html = Get-StudioAsset '/' 'text/html'
    if ($html -notmatch '<script\b[^>]*\bsrc="(/assets/[^"]+\.js)"') { throw 'Missing Studio entry module.' }
    Get-StudioAsset $Matches[1] 'text/javascript' | Out-Null
    if ($html -notmatch '<link\b[^>]*\bhref="(/assets/[^"]+\.css)"') { throw 'Missing Studio stylesheet.' }
    Get-StudioAsset $Matches[1] 'text/css' | Out-Null
    Get-StudioAsset '/sw.js' 'text/javascript' | Out-Null

    & node "$PSScriptRoot\..\web\scripts\verify-installed.mjs" $studio $Version
    $browserExitCode = $LASTEXITCODE

    $token = (Get-Content -LiteralPath "$studio\access.token" -Raw).Trim()
    $shutdown = Invoke-RestMethod "$api/shutdown" -Method Post -NoProxy -MaximumRedirection 0 -TimeoutSec 5 `
        -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body '{}' -StatusCodeVariable status
    if ($status -ne 202 -or $shutdown.status -ne 'shutting_down' -or -not $proc.WaitForExit(30000) -or
        $proc.ExitCode -ne 0 -or (Test-Path -LiteralPath "$studio\launch.json")) {
        throw 'Studio did not shut down cleanly.'
    }
} catch {
    if (-not $proc.HasExited) {
        $proc.Kill($true)
        $proc.WaitForExit()
    }
    throw
}

$p = Start-Process -FilePath $uninstall -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -WindowStyle Hidden -Wait -PassThru
if ($p.ExitCode -or (Test-Path "$install\start.cmd") -or (Test-Path $python) -or
    (Get-Content -LiteralPath $sentinel -Raw) -cne 'keep' -or -not (Test-Path "$root\data\.local\studio\studio.sqlite3")) {
    throw 'Uninstall or user data preservation failed.'
}
if ($browserExitCode -ne 0) { throw "Studio browser rendering failed: $browserExitCode" }
Write-Output 'Windows install, offline upgrade, runtime, launcher, Chromium rendering, health, shutdown and uninstall verified.'

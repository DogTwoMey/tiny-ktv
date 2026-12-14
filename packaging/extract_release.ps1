$ErrorActionPreference = 'Stop'
function Get-ArchiveHash([string]$Path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
    finally { $stream.Dispose(); $algorithm.Dispose() }
}
$archiveName = '@ARCHIVE@'
$expectedHash = '@CHECKSUM@'
$partCount = @PARTS@
$archive = Join-Path $PSScriptRoot $archiveName
$temporary = $archive + '.joining'
$destination = Join-Path $PSScriptRoot ([IO.Path]::GetFileNameWithoutExtension($archiveName))
if (Test-Path -LiteralPath $destination) { throw 'The extracted folder already exists. Use an empty folder.' }
if (-not (Test-Path -LiteralPath $archive)) {
    $output = [IO.File]::Open($temporary, [IO.FileMode]::Create)
    try {
        for ($index = 1; $index -le $partCount; $index++) {
            $part = $archive + ('.{0:D3}' -f $index)
            if (-not (Test-Path -LiteralPath $part)) { throw "Missing archive part: $part" }
            Write-Host "Joining $part"
            $inputStream = [IO.File]::OpenRead($part)
            try { $inputStream.CopyTo($output) } finally { $inputStream.Dispose() }
        }
    } finally { $output.Dispose() }
    if ((Get-ArchiveHash $temporary) -ne $expectedHash) {
        Remove-Item -LiteralPath $temporary
        throw 'Checksum mismatch. Download every part again.'
    }
    Move-Item -LiteralPath $temporary -Destination $archive
}
if ((Get-ArchiveHash $archive) -ne $expectedHash) { throw 'Archive checksum mismatch.' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
Write-Host 'Extracting tiny-ktv Studio...'
[IO.Compression.ZipFile]::ExtractToDirectory($archive, $PSScriptRoot)
Write-Host "Ready! Launch: $destination\start.cmd"

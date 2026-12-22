param([Parameter(Mandatory)][string]$Path)

$ErrorActionPreference = 'Stop'
if (-not $env:STUDIO_SIGNER_SUBJECT) { throw 'Set STUDIO_SIGNER_SUBJECT to the expected publisher subject.' }
$tool = Get-ChildItem -Path "$([Environment]::GetFolderPath('ProgramFilesX86'))\Windows Kits\10\bin\*\x64\signtool.exe" |
    Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
if (-not $tool) { throw 'Windows SDK SignTool x64 is required.' }
if ($env:STUDIO_CERT_THUMBPRINT -notmatch '^[a-fA-F0-9]{40}$') {
    throw 'Set STUDIO_CERT_THUMBPRINT to the code signing certificate thumbprint.'
}
& $tool.FullName sign /fd SHA256 /tr https://timestamp.acs.microsoft.com /td SHA256 /sha1 $env:STUDIO_CERT_THUMBPRINT $Path
if ($LASTEXITCODE) { throw "Signing failed: $LASTEXITCODE" }
& $tool.FullName verify /pa /all /tw $Path
if ($LASTEXITCODE) { throw "Signature validation failed: $LASTEXITCODE" }
$signature = Get-AuthenticodeSignature -LiteralPath $Path
if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate -or
    $signature.SignerCertificate.Subject -cne $env:STUDIO_SIGNER_SUBJECT) {
    throw 'Unexpected publisher or missing timestamp.'
}

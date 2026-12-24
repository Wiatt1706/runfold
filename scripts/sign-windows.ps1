param(
    [Parameter(Mandatory = $true)][string[]]$Files,
    [string]$PfxBase64 = $env:WINDOWS_CERT_PFX_BASE64,
    [string]$PfxPassword = $env:WINDOWS_CERT_PASSWORD,
    [string]$ExpectedThumbprint = $env:WINDOWS_CERT_SHA1,
    [string]$TimestampUrl = $(if ($env:WINDOWS_TIMESTAMP_URL) { $env:WINDOWS_TIMESTAMP_URL } else { "http://timestamp.digicert.com" }),
    [switch]$Required,
    [string]$ReportPath = ""
)

$ErrorActionPreference = "Stop"

function Write-SigningReport {
    param([bool]$Signed, [array]$Entries)
    if (-not $ReportPath) { return }
    $dir = Split-Path -Parent $ReportPath
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $existing = @()
    if (Test-Path $ReportPath) {
        try {
            $prev = Get-Content -LiteralPath $ReportPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($prev -and $prev.files) { $existing = @($prev.files) }
        } catch {
            $existing = @()
        }
    }
    $incoming = @($Entries)
    $names = @($incoming | ForEach-Object { $_.file })
    $merged = @($existing | Where-Object { $names -notcontains $_.file }) + $incoming
    $report = [ordered]@{
        schema = "runfold.windows.signing"
        schema_version = 1
        signed = [bool]$Signed
        verified_at = (Get-Date).ToUniversalTime().ToString("o")
        timestamp_url = $TimestampUrl
        expected_thumbprint = $ExpectedThumbprint
        files = $merged
    }
    $json = $report | ConvertTo-Json -Depth 6
    [IO.File]::WriteAllText($ReportPath, $json, (New-Object System.Text.UTF8Encoding($false)))
}

$resolvedFiles = @()
foreach ($file in $Files) {
    if (-not (Test-Path -LiteralPath $file)) { throw "Windows signing target not found: $file" }
    $resolvedFiles += (Resolve-Path -LiteralPath $file).Path
}

$hasCert = -not [string]::IsNullOrWhiteSpace($PfxBase64)
if ($hasCert -and [string]::IsNullOrWhiteSpace($PfxPassword)) {
    throw "WINDOWS_CERT_PFX_BASE64 is configured but WINDOWS_CERT_PASSWORD is missing."
}
if (-not $hasCert) {
    if ($Required) {
        throw "Windows code signing is required but WINDOWS_CERT_PFX_BASE64 is not configured."
    }
    if (-not [string]::IsNullOrWhiteSpace($ExpectedThumbprint)) {
        throw "WINDOWS_CERT_SHA1 is configured but WINDOWS_CERT_PFX_BASE64 is missing."
    }
    Write-Host "Windows code signing skipped (optional; set WINDOWS_CERT_PFX_BASE64 / WINDOWS_CERT_PASSWORD to enable)."
    Write-SigningReport -Signed $false -Entries @()
    return
}

$signtool = $null
$cmd = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
if ($cmd) { $signtool = $cmd.Source }
if (-not $signtool) {
    $kitsRoot = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    if (Test-Path -LiteralPath $kitsRoot) {
        $candidate = Get-ChildItem -LiteralPath $kitsRoot -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "x64" } | Sort-Object FullName | Select-Object -Last 1
        if ($candidate) { $signtool = $candidate.FullName }
    }
}
if (-not $signtool) {
    throw "signtool.exe was not found; install the Windows SDK signing tools before publishing signed builds."
}

$tempDir = Join-Path ([IO.Path]::GetTempPath()) ("runfold-sign-" + [guid]::NewGuid())
New-Item -ItemType Directory -Force -Path $tempDir | Out-Null
$tempPfx = Join-Path $tempDir "codesign.pfx"
try {
    try {
        $bytes = [Convert]::FromBase64String(($PfxBase64 -replace "\s", ""))
    } catch {
        throw "WINDOWS_CERT_PFX_BASE64 is not valid base64."
    }
    [IO.File]::WriteAllBytes($tempPfx, $bytes)

    foreach ($file in $resolvedFiles) {
        & $signtool sign /f $tempPfx /p $PfxPassword /fd SHA256 /tr $TimestampUrl /td SHA256 $file
        if ($LASTEXITCODE -ne 0) { throw "signtool failed to sign $file (exit $LASTEXITCODE)" }
    }
} finally {
    Remove-Item -LiteralPath $tempPfx -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
}

$normalizedExpected = ($ExpectedThumbprint -replace "[^0-9A-Fa-f]", "").ToUpperInvariant()
$entries = @()
foreach ($file in $resolvedFiles) {
    $sig = Get-AuthenticodeSignature -LiteralPath $file
    if (-not $sig -or $sig.Status -ne "Valid") {
        $statusText = if ($sig) { $sig.Status } else { "Missing" }
        throw "Authenticode verification failed for $file ($statusText)"
    }
    if (-not $sig.SignerCertificate) { throw "Missing signer certificate for $file" }
    if (-not $sig.TimeStamperCertificate) { throw "Missing RFC3161 timestamp for $file" }
    if ($normalizedExpected) {
        $actual = ($sig.SignerCertificate.Thumbprint -replace "[^0-9A-Fa-f]", "").ToUpperInvariant()
        if ($actual -ne $normalizedExpected) {
            throw "Signer thumbprint mismatch for ${file}: expected $normalizedExpected, got $actual"
        }
    }
    $entries += [ordered]@{
        file = [IO.Path]::GetFileName($file)
        status = [string]$sig.Status
        signer_subject = $sig.SignerCertificate.Subject
        signer_thumbprint = $sig.SignerCertificate.Thumbprint
        signer_not_after = $sig.SignerCertificate.NotAfter.ToUniversalTime().ToString("o")
        timestamp_subject = $sig.TimeStamperCertificate.Subject
        sha256 = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    Write-Host "Authenticode signed & verified: $file"
}
Write-SigningReport -Signed $true -Entries $entries

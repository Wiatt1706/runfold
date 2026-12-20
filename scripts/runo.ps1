param(
    [ValidateRange(1,65535)][int]$Port = 18766,
    [switch]$Check,
    [switch]$Local,
    [switch]$Studio,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if ($Local -and !$PSBoundParameters.ContainsKey('Port')) { $Port = 18767 }
& (Join-Path $PSScriptRoot "ensure-frontend.ps1")
if ($Check) {
    $exe = & (Join-Path $PSScriptRoot "build-runo.ps1") -Force
    & (Join-Path $root "backend/.venv/Scripts/python.exe") (Join-Path $root "frontend/tests/runo.py") --native $exe
    if ($LASTEXITCODE -ne 0) { throw "Runo native check failed ($LASTEXITCODE)" }
    return
}

# Reuse Studio when available. A background service started here remains
# under the regular launcher so closing Runo never shuts down its queue.
$previousPort = $env:AUTOFORGE_PORT
$previousVite = $env:AUTOFORGE_VITE_PORT
$previousData = $env:AUTOFORGE_DATA_DIR
$previousLocal = $env:RUNFOLD_RUNO_LOCAL
try {
    $env:AUTOFORGE_PORT = "$Port"
    if ($Local) {
        $env:RUNFOLD_RUNO_LOCAL = "1"
        $env:AUTOFORGE_DATA_DIR = Join-Path $root ".runfold/runo-local-$Port"
    }
    if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -notcontains $Port) {
        & (Join-Path $PSScriptRoot "start.ps1") -BackendOnly -ReuseBackend -NoReload -NoBrowser -Port $Port
    }
    $url = "http://127.0.0.1:$Port"
    $health = Invoke-RestMethod -Uri "$url/api/health" -UseBasicParsing -TimeoutSec 5 -MaximumRedirection 0
    if ($health.engine -notin @("Runfold", "Runfold Studio") -or $health.port -ne $Port) {
        throw "Port $Port does not belong to Runfold."
    }
    if ([bool]$health.runo_local -ne [bool]$Local) { throw "Port $Port is using a different Runfold profile." }
    if ($NoBrowser) { return }
    if ($Studio -or $health.runo_protocol -ne 1) {
        if (!$Studio) { Write-Warning "This backend predates Runo. Opening Studio." }
        Start-Process "$url/"
        return
    }
    try {
        $exe = & (Join-Path $PSScriptRoot "build-runo.ps1")
        $entry = Join-Path $root "backend/desktop_entry.py"
        if (Test-Path -LiteralPath $entry) {
            & (Join-Path $root "backend/.venv/Scripts/python.exe") $entry --show-orb
            if ($LASTEXITCODE -eq 0) { return }
        }
        $proc = Start-Process -FilePath $exe -WindowStyle Hidden -PassThru
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while (!$proc.HasExited -and $proc.MainWindowHandle -eq [IntPtr]::Zero -and $timer.Elapsed.TotalSeconds -lt 22) {
            Start-Sleep -Milliseconds 120
            $proc.Refresh()
        }
        if ($proc.HasExited -and $proc.ExitCode -ne 0) {
            if ($proc.ExitCode -eq 6) { Write-Host "Runo is already running on port $Port." }
            else { throw "Runo failed to open ($($proc.ExitCode)). Check the Studio service and WebView2." }
        }
        elseif (!$proc.HasExited) {
            if ($proc.MainWindowHandle -eq [IntPtr]::Zero) { throw "Runo is running but did not show a window." }
            Write-Host "Runo PID $($proc.Id)  $url/?runo=1"
        }
    } catch {
        Write-Warning "$($_.Exception.Message) Opening Runo in your browser."
        Start-Process "$url/?runo=1"
    }
} finally {
    $env:AUTOFORGE_PORT = $previousPort
    $env:AUTOFORGE_VITE_PORT = $previousVite
    $env:AUTOFORGE_DATA_DIR = $previousData
    $env:RUNFOLD_RUNO_LOCAL = $previousLocal
}

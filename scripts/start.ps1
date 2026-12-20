param(
    [Parameter(Position=0)]
    [ValidateSet("desktop","studio","start","dev","restart","stop","dev-stop","dev-restart","admin","tray","static","setup")]
    [string]$Action = "start",
    [Alias("BackendPort")][ValidateRange(1,65535)][int]$Port = 18766,
    [ValidateRange(1,65535)][int]$FrontendPort = 5173,
    [switch]$NoBrowser,
    [switch]$Tray,
    [switch]$Admin,
    [switch]$AppWindow,
    [switch]$Restart,
    [switch]$Stop,
    [switch]$BackendOnly,
    [switch]$FrontendOnly,
    [switch]$NoReload,
    [switch]$ReuseBackend
)

$Admin = $Admin -or $Action -eq "admin"
$Tray = $Tray -or $Action -eq "tray"
$Stop = $Stop -or $Action -in @("stop","dev-stop")
$Restart = $Restart -or $Action -in @("restart","dev-restart")
$static = $Tray -or $Action -eq "static"
if ($Stop -and $Restart) { throw "不能同时停止和重启" }
if ($BackendOnly -and $FrontendOnly) { throw "请选择一个服务" }
if ($static -and ($Restart -or $Stop -or $FrontendOnly -or $BackendOnly)) { throw "静态和托盘模式不支持开发服务参数" }
if (!$BackendOnly -and !$static -and $Action -notin @("desktop","studio") -and $Port -eq $FrontendPort) { throw "前后端端口不能相同" }
if ($ReuseBackend -and (!$BackendOnly -or $Stop -or $Restart)) { throw "仅在单独启动后端时支持复用" }
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$BackendDir = Join-Path $Root "backend"
$VenvDir = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPythonW = Join-Path $VenvDir "Scripts\pythonw.exe"

if ($Admin) {
    $isAdm = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdm) {
        $options = @($Action, "-Port", $Port, "-FrontendPort", $FrontendPort)
        foreach ($key in "NoBrowser","Tray","AppWindow","Restart","Stop","BackendOnly","FrontendOnly","NoReload","ReuseBackend") {
            if (Get-Variable -Name $key -ValueOnly) { $options += "-$key" }
        }
        Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" $options"
        exit 0
    }
}

if ($Action -in @("desktop","studio")) {
    if ($Tray -or $Restart -or $Stop -or $BackendOnly -or $FrontendOnly) { throw "请单独运行托盘或开发服务命令" }
    & (Join-Path $PSScriptRoot "runo.ps1") -Port $Port -Studio:($Action -eq "studio") -NoBrowser:$NoBrowser
    return
}

function Find-SystemPython {
    # Supports Python 3.10, 3.11, 3.12, 3.13, 3.14+ automatically!
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in @("-3.12", "-3.11", "-3.13", "-3.14", "-3.10", "-3")) {
            try {
                $p = (& py $v -c "import sys; print(sys.executable)" 2>$null)
                if ($LASTEXITCODE -eq 0 -and $p -and (Test-Path $p.Trim())) {
                    return $p.Trim()
                }
            } catch {}
        }
    }
    foreach ($cmd in @("python", "python3")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found -and $found.Source -notmatch "WindowsApps\\python\.exe$") {
            return $found.Source
        }
    }
    throw "未检测到可用的 Python 3.10+ 环境。推荐直接下载官网免安装 Windows .exe 安装包，或安装 Python 3.10~3.14 后重试。"
}

function Initialize-Backend {
    $requirements = Join-Path $BackendDir 'requirements.txt'
    $check = Join-Path $PSScriptRoot '_check_backend.py'
    $valid = $false
    if (Test-Path -LiteralPath $VenvPython) {
        try {
            & $VenvPython -c "import sys; sys.exit(0 if sys.version_info >= (3,10) and sys.prefix != sys.base_prefix else 1)"
            $valid = $LASTEXITCODE -eq 0
        } catch {}
    }
    if (!$valid) {
        $SysPy = Find-SystemPython
        Write-Host "[Runfold] 正在初始化项目虚拟环境..." -ForegroundColor Cyan
        & $SysPy -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) { throw "创建虚拟环境失败，请检查 Python 安装" }
    }
    & $VenvPython -c "import sys; sys.exit(0 if sys.version_info >= (3,10) and sys.prefix != sys.base_prefix else 1)"
    if ($LASTEXITCODE -ne 0) { throw "项目虚拟环境不可用，请安装 Python 3.10 或以上版本。推荐 Python 3.12。" }
    & $VenvPython -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('pip') else 1)"
    if ($LASTEXITCODE -ne 0) {
        & $VenvPython -m ensurepip --upgrade
        if ($LASTEXITCODE -ne 0) { throw "项目虚拟环境中的 pip 不可用" }
    }
    & $VenvPython $check $requirements
    if ($LASTEXITCODE -eq 0) { return }
    Write-Host "[Runfold] 正在补齐后端依赖，请勿关闭窗口..." -ForegroundColor Cyan
    & $VenvPython -m pip install --disable-pip-version-check --prefer-binary --timeout 30 --retries 2 -r $requirements
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "完整安装失败，暂时跳过可选 OCR 组件并检查核心依赖。"
        $coreFile = Join-Path $VenvDir 'runfold-core.txt'
        Get-Content -Encoding UTF8 $requirements | Where-Object { $_ -notmatch '^\s*(rapidocr|onnxruntime)\b' } |
            Set-Content -LiteralPath $coreFile -Encoding UTF8
        & $VenvPython -m pip install --disable-pip-version-check --prefer-binary --retries 2 -r $coreFile
        if ($LASTEXITCODE -ne 0) { throw "核心依赖安装失败，请检查上方 pip 报错，修复网络后重新双击启动。" }
    }
    & $VenvPython $check $requirements --core --repair
    if ($LASTEXITCODE -ne 0) { throw "核心依赖仍不完整，请检查上方列出的包和 Python 版本。" }
}

function Resolve-NodeExe {
    # 优先使用 PATH 中可用的、版本 >= 18 的 node；否则扫描 nvm 目录挑选最高版本
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd) {
        $ver = (& $cmd.Source --version) 2>$null
        if ($ver -match '^v(\d+)' -and [int]$Matches[1] -ge 18) { return $cmd.Source }
    }
    $roots = @($env:NVM_HOME, "$env:APPDATA\nvm", "$env:ProgramFiles\nvm", "D:\shenbo\Setup\nvm") |
        Where-Object { $_ -and (Test-Path $_) }
    $best = $null
    $bestMajor = 0
    foreach ($r in $roots) {
        foreach ($d in (Get-ChildItem $r -Directory -ErrorAction SilentlyContinue)) {
            $exe = Join-Path $d.FullName "node.exe"
            if (Test-Path $exe) {
                $v = (& $exe --version) 2>$null
                if ($v -match '^v(\d+)') {
                    $m = [int]$Matches[1]
                    if ($m -ge 18 -and $m -gt $bestMajor) { $best = $exe; $bestMajor = $m }
                }
            }
        }
    }
    return $best
}

function Test-Listening([int]$Number) {
    return [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Number
}

$RunDir = Join-Path $Root ".runfold"
$FrontendDir = Join-Path $Root "frontend"
$Vite = Join-Path $FrontendDir "node_modules\vite\bin\vite.js"
. (Join-Path $PSScriptRoot 'frontend-deps.ps1')

function Get-ManagedProcess($Service) {
    if (!(Test-Path $Service.State)) { return }
    $record = Get-Content -LiteralPath $Service.State -Raw -Encoding UTF8 | ConvertFrom-Json
    $proc = Get-Process -Id $record.id -ErrorAction SilentlyContinue
    if (!$proc -or $proc.StartTime.ToUniversalTime().Ticks -ne $record.created) { return }
    $info = Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.Id)"
    $markers = @($Service.Marker)
    if ($Service.Name -eq "backend") {
        $markers = @((Join-Path $PSScriptRoot "_api_watch.py"), "--app-dir `"$BackendDir`"")
    }
    if ($info -and !$info.CommandLine) {
        $isAdm = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        if (-not $isAdm) {
            throw "检测到旧的 $($Service.Name) 进程 (PID $($proc.Id)) 是以管理员身份启动的，当前普通权限无法重启或停止它。请右键「启动_Runfold.bat」选择「以管理员身份运行」。"
        }
    }
    if (!$info -or !$info.CommandLine -or !($markers | Where-Object { $info.CommandLine.Contains($_) }) -or
        $info.CommandLine -notmatch ("--port " + $Service.Port + "( |$)")) {
        throw "无法确认 $($Service.Name) 进程归属，已取消操作。请检查权限和 $($Service.State)"
    }
    return $proc
}

function Get-UnrecordedService($Service) {
    # Recover if .runfold state is missing, or migrate a legacy launcher from this checkout.
    $listeners = @(Get-NetTCPConnection -LocalPort $Service.Port -State Listen -ErrorAction SilentlyContinue)
    if ($listeners.Count -ne 1) { return }
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listeners[0].OwningProcess)"
    if (!$owner) { return }
    if ($Service.Name -eq "frontend") {
        if ($owner.Name -ne "node.exe" -or !$owner.CommandLine -or
            !$owner.CommandLine.Contains($Vite) -or
            $owner.CommandLine -notmatch ("--port " + $Service.Port + "( |$)")) { return }
        return Get-Process -Id $owner.ProcessId -ErrorAction SilentlyContinue
    }
    if ($owner.Name -ne "python.exe") { return }
    $watchScript = Join-Path $PSScriptRoot "_api_watch.py"
    $appDirMarker = "--app-dir `"$BackendDir`""
    if ($owner.CommandLine -and $owner.CommandLine.Contains($appDirMarker) -and
        $owner.CommandLine -match ("--port " + $Service.Port + "( |$)")) {
        return Get-Process -Id $owner.ProcessId -ErrorAction SilentlyContinue
    }
    $launcher = Get-CimInstance Win32_Process -Filter "ProcessId=$($owner.ParentProcessId)"
    if (!$launcher -or $launcher.ExecutablePath -ne $VenvPython -or $launcher.CreationDate -gt $owner.CreationDate) { return }
    if ($launcher.CommandLine -and $launcher.CommandLine.Contains($watchScript) -and
        $launcher.CommandLine -match ("--port " + $Service.Port + "( |$)")) {
        return Get-Process -Id $launcher.ProcessId -ErrorAction SilentlyContinue
    }
    $suffix = " -m uvicorn main:app --host 0.0.0.0 --port $($Service.Port)"
    if ($owner.CommandLine -notin @("`"$($owner.ExecutablePath)`"$suffix", "$($owner.ExecutablePath)$suffix")) { return }
    if ($launcher.CommandLine -notin @("`"$VenvPython`"$suffix", "$VenvPython$suffix")) { return }
    $proc = Get-Process -Id $launcher.ProcessId -ErrorAction SilentlyContinue
    if (!$proc) { return }
    try {
        $health = Invoke-RestMethod -Uri $Service.Probe -UseBasicParsing -TimeoutSec 3
        if ($health.engine -notin @("Runfold", "Runfold Studio") -or $health.port -ne $Service.Port -or $health.is_frozen) { return }
    } catch { return }
    $Service.Legacy = $true
    return $proc
}

function Clear-DevCache([bool]$ClearBackend, [bool]$ClearFrontend) {
    Write-Host "[Runfold] 正在清理前后端缓存..." -ForegroundColor Cyan
    if ($ClearBackend) {
        Get-ChildItem -LiteralPath $BackendDir -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notin @('.venv', 'build', 'dist') } |
            ForEach-Object {
                if ($_.Name -eq '__pycache__') {
                    Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
                } else {
                    Get-ChildItem -LiteralPath $_.FullName -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue |
                        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
    }
    if ($ClearFrontend) {
        foreach ($target in @(
            (Join-Path $FrontendDir "node_modules\.vite"),
            (Join-Path $FrontendDir "tsconfig.tsbuildinfo")
        )) {
            if (Test-Path -LiteralPath $target) {
                Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Get-ServiceTree($Process) {
    if ($Process.HasExited) { return }
    $Process
    # Only follow the venv launcher, Uvicorn worker and Vite's esbuild helper.
    # Browsers and other applications opened by workflows must survive a restart.
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($Process.Id)" |
        Where-Object { ($_.Name -eq "python.exe" -and $_.CommandLine -match "uvicorn main:app|_api_watch\.py|multiprocessing\.spawn") -or
                       ($_.Name -eq "esbuild.exe" -and $_.CommandLine -match "--service=") } |
        ForEach-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
    foreach ($child in $children) { Get-ServiceTree $child }
}

function Stop-ServiceProcess($Process) {
    # Snapshot before closing the venv launcher: its console can exit with it.
    $tree = @(Get-ServiceTree $Process)
    $entry = Join-Path $BackendDir "desktop_entry.py"
    if ($Process.ProcessName -eq "python" -and (Test-Path -LiteralPath $entry)) {
        & $VenvPython $entry --stop-owner $tree.Id
        if ($LASTEXITCODE -eq 0 -and $Process.WaitForExit(7000)) { return }
    }
    foreach ($item in $tree) {
        if (!$item.HasExited) {
            try { $item.Kill() } catch { if (!$item.HasExited) { throw } }
            if (!$item.WaitForExit(5000)) { throw "进程 $($item.Id) 未退出" }
        }
    }
}

function Test-ProjectOwned($Info) {
    # Anything running out of this checkout (venv python, tray app, Vite) is ours to stop.
    if (!$Info) { return $false }
    foreach ($text in @($Info.ExecutablePath, $Info.CommandLine)) {
        if ($text -and $text.Contains($Root)) { return $true }
    }
    return $false
}

function Get-ProcessDescendants([int]$Id) {
    foreach ($child in @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$Id" -ErrorAction SilentlyContinue)) {
        $child.ProcessId
        Get-ProcessDescendants $child.ProcessId
    }
}

function Get-ProtectedProcessIds {
    # Never stop this PowerShell window or the shells above it.
    $ids = @($PID)
    $current = $PID
    for ($i = 0; $i -lt 10; $i++) {
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$current" -ErrorAction SilentlyContinue
        if (!$info -or !$info.ParentProcessId -or $info.ParentProcessId -le 4) { break }
        $current = [int]$info.ParentProcessId
        $ids += $current
    }
    return $ids
}

function Stop-PortBlocker([int]$Port) {
    # Kill whatever holds the port so a restart never depends on manual cleanup.
    $owners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique | Where-Object { $_ -gt 4 })
    if ($owners.Count -eq 0) { return (Test-Listening $Port) }
    $protected = @(Get-ProtectedProcessIds)
    $targets = New-Object System.Collections.Generic.List[int]
    $owners_seen = @()
    foreach ($ownerId in $owners) {
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction SilentlyContinue
        if (!$info -or $protected -contains $ownerId) { continue }
        if ($info.Name -in @("System", "Idle", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "smss.exe", "winlogon.exe", "svchost.exe")) {
            throw "端口 $Port 被系统进程 $($info.Name) (PID $ownerId) 占用，无法自动结束。请使用 -Port 指定其他端口。"
        }
        $label = if (Test-ProjectOwned $info) { "$($info.Name) (PID $ownerId)" } else { "$($info.Name) (PID $ownerId, 非本项目)" }
        $owners_seen += $label
        foreach ($childId in @(Get-ProcessDescendants $ownerId)) {
            if (!$targets.Contains($childId)) { $targets.Add($childId) }
        }
        if (!$targets.Contains($ownerId)) { $targets.Add($ownerId) }
        # A project launcher above the listener (dev watcher, tray host) would respawn it.
        $parentId = $info.ParentProcessId
        for ($i = 0; $i -lt 10 -and $parentId -gt 4 -and $protected -notcontains $parentId; $i++) {
            $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$parentId" -ErrorAction SilentlyContinue
            if (!$parent -or !(Test-ProjectOwned $parent)) { break }
            if (!$targets.Contains($parentId)) { $targets.Add($parentId) }
            $parentId = $parent.ParentProcessId
        }
    }
    if ($targets.Count -eq 0) { return (Test-Listening $Port) }
    Write-Host "[Runfold] 端口 $Port 被 $($owners_seen -join '、') 占用，正在自动结束以重新启动..." -ForegroundColor Yellow
    foreach ($targetId in $targets) {
        $proc = Get-Process -Id $targetId -ErrorAction SilentlyContinue
        if (!$proc -or $proc.HasExited) { continue }
        try { $proc.Kill() } catch {
            if (!$proc.HasExited) {
                throw "无法结束占用端口 $Port 的进程 $targetId（$($proc.ProcessName)），权限不足。请右键「启动_Runfold.bat」选择「以管理员身份运行」。"
            }
        }
        $proc.WaitForExit(5000) | Out-Null
    }
    for ($i = 0; $i -lt 50 -and (Test-Listening $Port); $i++) { Start-Sleep -Milliseconds 200 }
    return (Test-Listening $Port)
}

function Wait-Ready($Service) {
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    while (!$Service.Process.HasExited -and [DateTime]::UtcNow -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $Service.Probe -UseBasicParsing -TimeoutSec 2
            if ($Service.Name -eq "frontend") {
                if ($response.Content -match "/@vite/client") { return }
            } elseif (($response.Content | ConvertFrom-Json).engine -in @("Runfold", "Runfold Studio")) { return }
        } catch {}
        Start-Sleep -Milliseconds 300
    }
    throw "$($Service.Name) 未就绪，请检查 $($Service.Log) 或执行 restart"
}

function Invoke-Development {
    if ($Action -eq "setup") {
        if (!$FrontendOnly) { Initialize-Backend }
        if (!$BackendOnly) { Initialize-FrontendDependencies (Resolve-NodeExe) }
        Write-Host "[Runfold] 依赖检查完成。"
        return
    }
    $services = @()
    $url = "http://127.0.0.1:$Port"
    if (!$FrontendOnly) {
        $env:AUTOFORGE_PORT = "$Port"
        $env:RUNFOLD_SERVICE_TRAY = "$Port"
        $env:AUTOFORGE_VITE_PORT = if (!$BackendOnly) { "$FrontendPort" }
        $marker = Join-Path $PSScriptRoot "_api_watch.py"
        $arguments = "`"$marker`" --port $Port"
        if ($NoReload) {
            $marker = "--app-dir `"$BackendDir`""
            $bindAddress = if ($env:RUNFOLD_RUNO_LOCAL -eq '1') { '127.0.0.1' } else { '0.0.0.0' }
            $arguments = "-m uvicorn main:app $marker --host $bindAddress --port $Port"
        }
        $services += @{
            Name="backend"; Port=$Port; Dir=$BackendDir; Exe=$VenvPython; Peer=$env:AUTOFORGE_VITE_PORT
            Args=$arguments; Marker=$marker; Probe="$url/api/health"
        }
    }
    if (!$BackendOnly) {
        $env:VITE_BACKEND_PORT = "$Port"
        $url = "http://127.0.0.1:$FrontendPort"
        $services += @{
            Name="frontend"; Port=$FrontendPort; Dir=$FrontendDir; Marker=$Vite; Peer=$env:VITE_BACKEND_PORT
            Args="`"$Vite`" --port $FrontendPort --strictPort --force"; Probe="$url/"
        }
    }
    foreach ($svc in $services) {
        $prefix = Join-Path $RunDir "$($svc.Name)-$($svc.Port)"
        $svc.State = "$prefix.json"
        $svc.Log = "$prefix.err.log"
        $svc.Output = "$prefix.out.log"
        # Recheck under dev.lock. A second desktop launch must never restart
        # an active queue or terminate another program that acquired the port.
        if ($ReuseBackend -and (Test-Listening $svc.Port)) { return }
        $svc.Process = Get-ManagedProcess $svc
        if ($ReuseBackend) {
            if ($svc.Process) { Wait-Ready $svc; return }
            continue
        }
        if ($Stop) { continue }
        if (!$svc.Process -and (Test-Listening $svc.Port)) {
            $svc.Process = Get-UnrecordedService $svc
        }
        if (!$svc.Process -and (Test-Listening $svc.Port) -and (Stop-PortBlocker $svc.Port)) {
            throw "端口 $($svc.Port) 被占用，结束占用进程后仍未释放。请检查占用进程或指定 -Port 和 -FrontendPort。"
        }
    }
    $node = $null
    if (!$Stop) {
        if (!$FrontendOnly) { Initialize-Backend }
        if (!$BackendOnly) {
            $node = Resolve-NodeExe
            Initialize-FrontendDependencies $node
            $services[-1].Exe = $node
        }
    }
    foreach ($svc in $services) {
        if ($svc.Process) {
            if ($svc.Legacy) {
                $active = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/runs/active" -UseBasicParsing -TimeoutSec 3
                if ($active) { throw "旧版工作台仍在执行任务，请等待任务结束后再启动开发环境。" }
                Write-Host "已确认旧版后端属于当前项目，正在切换到开发模式..."
            } elseif (!$Stop) {
                Write-Host "[Runfold] 正在停止旧的 $($svc.Name) 进程 (PID $($svc.Process.Id)) 以重启..." -ForegroundColor Yellow
            }
            Stop-ServiceProcess $svc.Process
            $svc.Process = $null
            if (Test-Path -LiteralPath $svc.State) {
                Remove-Item -LiteralPath $svc.State -Force -ErrorAction SilentlyContinue
            }
            for ($i=0; $i -lt 50 -and (Test-Listening $svc.Port); $i++) { Start-Sleep -Milliseconds 200 }
            if (Test-Listening $svc.Port) { throw "端口 $($svc.Port) 未释放，请检查占用进程。" }
        }
    }
    if ($Stop) { Write-Host "所选开发服务已停止（仅管理本项目启动的实例）"; return }
    if (!$ReuseBackend) { Clear-DevCache (!$FrontendOnly) (!$BackendOnly) }
    if (!$BackendOnly -and !$FrontendOnly) {
        # LAN phones and public links use the backend's static files, even in development.
        & (Join-Path $PSScriptRoot 'ensure-frontend.ps1') -NodeExe $node -Development -Force
    }
    $started = @()
    try {
        foreach ($svc in $services) {
            $svc.Process = Start-Process -FilePath $svc.Exe -ArgumentList $svc.Args -WorkingDirectory $svc.Dir -WindowStyle Hidden -PassThru -RedirectStandardError $svc.Log -RedirectStandardOutput $svc.Output
            $started += $svc.Process
            @{ id=$svc.Process.Id; created=$svc.Process.StartTime.ToUniversalTime().Ticks
               args=$svc.Args; peer=$svc.Peer } |
                ConvertTo-Json | Set-Content -LiteralPath $svc.State -Encoding UTF8
            Wait-Ready $svc
            Write-Host "$($svc.Name) 已就绪，PID $($svc.Process.Id)，端口 $($svc.Port)"
        }
    } catch {
        foreach ($proc in $started) { Stop-ServiceProcess $proc }
        throw
    }
    Write-Host "Runfold $url  日志 $RunDir"
    if (!$NoBrowser -and !$BackendOnly) {
        Start-Process $url
    }
}

if (!$static) {
    [IO.Directory]::CreateDirectory($RunDir) | Out-Null
    try {
        $lock = [IO.File]::Open((Join-Path $RunDir "dev.lock"), "OpenOrCreate", "ReadWrite", "None")
    } catch [IO.IOException] { throw "另一个启动或停止操作正在执行，请稍后重试。" }
    try { Invoke-Development } finally { $lock.Dispose() }
    exit 0
}

Initialize-Backend
$env:AUTOFORGE_VITE_PORT = $null
& (Join-Path $PSScriptRoot "ensure-frontend.ps1") -NodeExe (Resolve-NodeExe)
$env:AUTOFORGE_PORT = "$Port"
$Url = "http://127.0.0.1:$Port"

if ($Tray) {
    $entry = Join-Path $BackendDir "desktop_entry.py"
    $exe = if (Test-Path $VenvPythonW) { $VenvPythonW } else { $VenvPython }
    $options = if ($NoBrowser) { "--no-browser" } else { "--studio" }
    Start-Process -FilePath $exe -ArgumentList "`"$entry`" $options" -WorkingDirectory $BackendDir -WindowStyle Hidden
    exit 0
}

# Reuse a running Studio service. Never terminate an unrelated port owner.
$reuseStudio = $false
if (Test-Listening $Port) {
    try {
        $health = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 3 -UseBasicParsing
        $reuseStudio = $health.engine -in @("Runfold", "Runfold Studio")
    } catch {}
    if (-not $reuseStudio -and (Stop-PortBlocker $Port)) {
        throw "端口 $Port 被占用，结束占用进程后仍未释放，请使用 -Port 指定其他端口。"
    }
    Write-Host "[Runfold] 已有工作台运行，复用现有服务。后端代码更新后请重新启动服务。" -ForegroundColor Yellow
}

Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "  Runfold [源码启动] · 与正式版 .exe (:18765) 隔离运行" -ForegroundColor Cyan
Write-Host "  控制台地址: $Url" -ForegroundColor Green
Write-Host "  数据目录:   $Root\data" -ForegroundColor Gray
Write-Host "  紧急停止热键: F12 (操控向日葵/管理员窗口请右键「以管理员身份运行」)" -ForegroundColor Yellow
Write-Host "=====================================================" -ForegroundColor Cyan

if (-not $NoBrowser) {
    $openStudio = {
        param($u, $useApp)
        for ($i = 0; $i -lt 50; $i++) {
            try {
                $r = Invoke-WebRequest -Uri "$u/api/health" -UseBasicParsing -TimeoutSec 1
                if ($r.StatusCode -eq 200) { break }
            } catch {}
            Start-Sleep -Milliseconds 250
        }
        $browser = @(
            "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
            "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
            "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe",
            "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
        ) | Where-Object { Test-Path $_ } | Select-Object -First 1

        if ($useApp -and $browser) {
            Start-Process $browser -ArgumentList "--app=$u", "--window-size=1480,920"
        } else {
            Start-Process $u
        }
    }
    if ($reuseStudio) {
        & $openStudio $Url $AppWindow.IsPresent
    } else {
        Start-Job -ScriptBlock $openStudio -ArgumentList $Url, $AppWindow.IsPresent | Out-Null
    }
}
if ($reuseStudio) { return }

Set-Location $BackendDir
$env:RUNFOLD_SERVICE_TRAY = "$Port"
& $VenvPython -m uvicorn main:app --host 0.0.0.0 --port $Port

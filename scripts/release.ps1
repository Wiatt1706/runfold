<#
.SYNOPSIS
  Runfold — 分通道发版脚本（桌面端 / 手机 App 独立版本、独立校验、独立打包）
.DESCRIPTION
  发布轨道：
    -Target desktop : 仅发布 Windows 桌面端与配套 Web 工作台（tag: desktop-vX.Y.Z）
    -Target mobile  : 仅发布 Android App（tag: mobile-vX.Y.Z）
    -Target all     : 双端同版本联合发布（tag: vX.Y.Z）
    -Target auto    : 默认。根据上次发布标签以来的改动路径自动判断唯一轨道；
                      若同时涉及多端或仅有共享前端改动，会要求显式指定 -Target，避免误发。
.EXAMPLE
  .\scripts\release.ps1 -Target desktop -Version 2.26.0 -Notes "- 桌面端功能更新"
.EXAMPLE
  .\scripts\release.ps1 -Target mobile -Version 2.26.0 -Notes "- 手机 App 更新"
.EXAMPLE
  .\scripts\release.ps1 -Target all -Version 2.27.0 -Notes "- 双端同步发布" -Push
#>
param(
    [ValidateSet("auto", "desktop", "mobile", "all")]
    [string]$Target = "auto",
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [string]$Notes = "功能优化与稳定性提升",
    [switch]$SkipChecks,
    [switch]$Push
)

$ErrorActionPreference = "Stop"
$Ver = $Version.Trim().TrimStart("v", "V")
if ($Ver -notmatch '^\d+\.\d+\.\d+$') {
    throw "版本号格式必须为 X.Y.Z（例如 2.26.0），当前收到: $Version"
}
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

function Resolve-ReleaseTarget {
    param([string]$Requested)
    if ($Requested -ne "auto") { return $Requested }
    if (-not (Test-Path ".git")) {
        throw "当前目录不是 Git 仓库，无法自动判断发布范围，请显式指定 -Target desktop|mobile|all"
    }
    $lastTag = (& git describe --tags --abbrev=0 2>$null | Select-Object -First 1)
    $changed = @()
    if ($lastTag) {
        $changed += @(& git diff --name-only "$lastTag..HEAD")
    }
    $working = @(& git status --porcelain | ForEach-Object {
        $line = [string]$_
        if ($line.Length -gt 3) { $line.Substring(3).Trim() }
    })
    $changed += $working
    $changed = @($changed | Where-Object { $_ } | ForEach-Object { $_ -replace '\\', '/' } | Sort-Object -Unique)
    if ($changed.Count -eq 0) {
        throw "未检测到自上次发布以来的改动，请显式指定 -Target desktop|mobile|all"
    }
    $hasMobile = $false
    $hasDesktop = $false
    $hasShared = $false
    foreach ($path in $changed) {
        if ($path -match '^mobile-app/') { $hasMobile = $true }
        elseif ($path -match '^(backend|packaging|runo-desktop|native-core|scripts|\.github)/' -or $path -match '^packaging/') { $hasDesktop = $true }
        elseif ($path -match '^frontend/') { $hasShared = $true }
    }
    if (-not $hasMobile -and -not $hasDesktop -and -not $hasShared) {
        throw "自上次发布以来未检测到桌面端或手机 App 相关代码改动，请显式指定 -Target desktop|mobile|all"
    }
    if ($hasMobile -and -not $hasDesktop -and -not $hasShared) { return "mobile" }
    if ($hasDesktop -and -not $hasMobile -and -not $hasShared) { return "desktop" }
    if ($hasShared -and -not $hasMobile -and -not $hasDesktop) {
        throw "仅检测到共享前端（frontend/）改动，无法判断应发布桌面端还是手机 App，请显式指定 -Target desktop、mobile 或 all"
    }
    throw "检测到跨端改动（桌面=$hasDesktop 手机=$hasMobile 共享前端=$hasShared），请显式指定 -Target desktop|mobile|all"
}

$Target = Resolve-ReleaseTarget -Requested $Target
$Tag = switch ($Target) {
    "desktop" { "desktop-v$Ver" }
    "mobile" { "mobile-v$Ver" }
    default { "v$Ver" }
}
$TargetLabel = switch ($Target) {
    "desktop" { "Windows 桌面端" }
    "mobile" { "Android 手机 App" }
    default { "桌面端 + 手机 App 联合" }
}
Write-Host "=== Preparing Runfold Release $Tag ($TargetLabel) ===" -ForegroundColor Cyan

$versionFiles = New-Object System.Collections.Generic.List[string]
if ($Target -eq "desktop" -or $Target -eq "all") {
    $versionFiles.AddRange([string[]]@(
        "backend/app/config.py",
        "frontend/src/constants/release.ts",
        "frontend/package.json",
        "packaging/AutoForgeSetup.iss",
        "packaging/version_info.txt"
    ))
}

if ($Target -eq "mobile" -or $Target -eq "all") {
    $versionFiles.Add("mobile-app/package.json")
    $versionFiles.Add("frontend/src/constants/release.ts")
}

$versionFiles = @($versionFiles | Sort-Object -Unique)
Write-Host "Syncing $Target version metadata to v$Ver ..." -ForegroundColor Yellow
$syncPython = if (Test-Path "backend\.venv\Scripts\python.exe") { "backend\.venv\Scripts\python.exe" } else { "python" }
& $syncPython "scripts\sync_version.py" --target $Target --version $Ver
if ($LASTEXITCODE -ne 0) { throw "Version metadata sync failed" }

if (-not $SkipChecks) {
    Write-Host "[1/4] Running frontend unit tests, strict TypeScript check & Vite build..." -ForegroundColor Yellow
    Push-Location "frontend"
    try {
        pnpm test
        if ($LASTEXITCODE -ne 0) { throw "Frontend unit tests failed" }
        node node_modules/typescript/bin/tsc --noEmit --noUnusedLocals --noUnusedParameters
        if ($LASTEXITCODE -ne 0) { throw "TypeScript strict check failed" }
        pnpm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend production build failed" }
    } finally {
        Pop-Location
    }

    if ($Target -eq "desktop" -or $Target -eq "all") {
        $previousDataDir = $env:AUTOFORGE_DATA_DIR
        $tempDataDir = Join-Path $env:TEMP ("runfold-release-gate-" + [guid]::NewGuid())
        New-Item -ItemType Directory -Force -Path $tempDataDir | Out-Null
        if ((Test-Path "native-core\Cargo.toml") -and (Test-Path "backend\.venv\Scripts\maturin.exe")) {
            Write-Host "[1.5/4] Checking & rebuilding native-core Rust extension..." -ForegroundColor Yellow
            Push-Location "native-core"
            try {
                $env:PYO3_PYTHON = (Resolve-Path "..\backend\.venv\Scripts\python.exe").Path
                cargo fmt --check
                if ($LASTEXITCODE -ne 0) { throw "Rust formatting check failed" }
                cargo clippy --workspace --all-targets -- -D warnings
                if ($LASTEXITCODE -ne 0) { throw "Rust clippy check failed" }
                cargo test -p runfold-win32
                if ($LASTEXITCODE -ne 0) { throw "Rust native-core tests failed" }
                & "..\backend\.venv\Scripts\maturin.exe" develop --release
                if ($LASTEXITCODE -ne 0) { throw "maturin develop --release failed" }
            } finally {
                Pop-Location
            }
        }
        Push-Location "backend"
        try {
            $env:AUTOFORGE_DATA_DIR = $tempDataDir

            Write-Host "[2/4] Running full backend unit test suite..." -ForegroundColor Yellow
            & ".\.venv\Scripts\python.exe" -m unittest discover -s . -p "test_*.py"
            if ($LASTEXITCODE -ne 0) { throw "Backend unit test suite failed" }

            Write-Host "[3/4] Running backend verify_all E2E suite..." -ForegroundColor Yellow
            & ".\.venv\Scripts\python.exe" verify_all.py
            if ($LASTEXITCODE -ne 0) { throw "Backend verify_all.py failed" }

            Write-Host "[4/4] Running desktop_entry --self-test gate..." -ForegroundColor Yellow
            & ".\.venv\Scripts\python.exe" desktop_entry.py --self-test
            if ($LASTEXITCODE -ne 0) { throw "desktop_entry.py --self-test failed" }
        } finally {
            $env:AUTOFORGE_DATA_DIR = $previousDataDir
            Pop-Location
            Remove-Item -Recurse -Force $tempDataDir -ErrorAction SilentlyContinue
        }
    } else {
        Write-Host "Mobile track: skipping desktop-only backend/native gates (frontend bundled SPA already verified)." -ForegroundColor DarkGray
    }
}

if (-not (Test-Path ".git")) {
    Write-Host "`n版本文件已同步并校验通过！当前目录尚未初始化主代码 Git 仓库。" -ForegroundColor Yellow
    Write-Host "请按 RELEASE_GUIDE.md 绑定 GitHub 主仓库后提交并推送标签 $Tag。" -ForegroundColor Yellow
    exit 0
}

if (& git rev-parse -q --verify "refs/tags/$Tag") {
    throw "标签 $Tag 已存在，请更换版本号或轨道"
}

& git add $versionFiles
if (& git diff --cached --quiet) {
    Write-Host "版本号未发生变化，跳过提交，直接在当前提交上打标 $Tag" -ForegroundColor DarkGray
} else {
    & git commit -m "chore(release): $Tag"
    if ($LASTEXITCODE -ne 0) { throw "Git commit failed" }
}
& git tag -a $Tag -m $Notes
if ($LASTEXITCODE -ne 0) { throw "Git tag failed" }

if ($Push) {
    Write-Host "Pushing branch and tag $Tag to origin..." -ForegroundColor Cyan
    & git push origin HEAD
    if ($LASTEXITCODE -ne 0) { throw "Git push failed" }
    & git push origin $Tag
    if ($LASTEXITCODE -ne 0) { throw "Git tag push failed" }
    Write-Host "`n已推送 $Tag！GitHub Actions 仅构建并发布对应平台产物，latest.json 将自动合并保留另一平台最新版本。" -ForegroundColor Green
} else {
    Write-Host "`n已提交版本并打好本地标签 $Tag！确认无误后执行以下命令触发对应平台构建：" -ForegroundColor Green
    Write-Host "  git push origin HEAD; git push origin $Tag" -ForegroundColor White
}

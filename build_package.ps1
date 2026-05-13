<#
.SYNOPSIS
    Monitor Offline Deployment Packager
.DESCRIPTION
    Run on dev machine. Produces a self-contained folder that runs
    on any Windows machine with zero installation required.
    Settings files (db_connections.json, moisture_config.json, config.json)
    are stored in app\data\ and are NOT overwritten during code-only updates.
.EXAMPLE
    # 只打包程式碼（最快，給已部署過的機器更新用）
    powershell -ExecutionPolicy Bypass -File "build_package.ps1" -AppOnly -SkipSettings

    # 程式碼 + Python（pip 套件沒有變，但要更新 Python 環境）
    powershell -ExecutionPolicy Bypass -File "build_package.ps1" -SkipPythonDownload -SkipSettings

    # 全新部署（含下載 Python + config.json）
    powershell -ExecutionPolicy Bypass -File "build_package.ps1"
#>

param(
    [string]$OutputDir     = "Monitor_Deploy_$(Get-Date -Format 'MMdd')",
    [string]$PythonVersion = "3.12.10",
    [string]$SystemPython  = "C:/Users/foresight/AppData/Local/Programs/Python/Python312/python.exe",
    [switch]$SkipPythonDownload,
    [switch]$SkipSettings,
    [switch]$AppOnly
)

$ErrorActionPreference = "Continue"
$ProgressPreference    = "SilentlyContinue"

$ScriptDir = $PSScriptRoot
$DeployDir = Join-Path $ScriptDir $OutputDir
$AppDir    = Join-Path $DeployDir "app"
$DataDir   = Join-Path $AppDir "data"
$PythonDir = Join-Path $DeployDir "python"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Monitor Deploy Packager" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# ------------------------------------------
# Step 1: Clean output directory
# ------------------------------------------
Write-Host "[1/5] Cleaning output directory..." -ForegroundColor Yellow
if (Test-Path $DeployDir) { Remove-Item -Recurse -Force $DeployDir }
New-Item -ItemType Directory -Path $DeployDir -Force | Out-Null
New-Item -ItemType Directory -Path $AppDir    -Force | Out-Null

# ------------------------------------------
# Step 2-3: Python environment
# ------------------------------------------
if ($AppOnly) {
    Write-Host "[2/5] Skip Python (-AppOnly)" -ForegroundColor DarkGray
    Write-Host "[3/5] Skip site-packages (-AppOnly)" -ForegroundColor DarkGray
} else {
    $PythonZip     = "python-$PythonVersion-embed-amd64.zip"
    $PythonUrl     = "https://www.python.org/ftp/python/$PythonVersion/$PythonZip"
    $PythonZipPath = Join-Path $ScriptDir $PythonZip

    if (-not $SkipPythonDownload) {
        Write-Host "[2/5] Downloading embedded Python $PythonVersion ..." -ForegroundColor Yellow
        if (-not (Test-Path $PythonZipPath)) {
            Write-Host "  Downloading $PythonUrl ..."
            Invoke-WebRequest -Uri $PythonUrl -OutFile $PythonZipPath
            Write-Host "  Download complete" -ForegroundColor Green
        } else {
            Write-Host "  Zip already cached, skipping download" -ForegroundColor DarkGray
        }
    } else {
        Write-Host "[2/5] Skip download (-SkipPythonDownload)" -ForegroundColor DarkGray
    }

    Write-Host "  Extracting to $PythonDir ..."
    Expand-Archive -Path $PythonZipPath -DestinationPath $PythonDir -Force

    $pthFile = Join-Path $PythonDir "python312._pth"
    if (Test-Path $pthFile) {
        $pthContent = "python312.zip`r`n.`r`nLib/site-packages`r`n../app`r`nimport site`r`n"
        [System.IO.File]::WriteAllText($pthFile, $pthContent)
        Write-Host "  Modified python312._pth" -ForegroundColor Green
    }

    # -- Step 3: Copy site-packages --
    Write-Host "[3/5] Copying site-packages ..." -ForegroundColor Yellow

    # Write Python helpers to temp files to avoid PS argument-parsing issues
    $tmp1 = [System.IO.Path]::GetTempFileName() + ".py"
    $tmp2 = [System.IO.Path]::GetTempFileName() + ".py"
    [System.IO.File]::WriteAllText($tmp1, "import sysconfig; print(sysconfig.get_path('purelib'))")
    [System.IO.File]::WriteAllText($tmp2, "import site; print(site.getusersitepackages())")

    $sysPackagesPath  = (& $SystemPython $tmp1).Trim()
    $userPackagesPath = (& $SystemPython $tmp2).Trim()

    Remove-Item $tmp1, $tmp2 -Force -ErrorAction SilentlyContinue

    Write-Host "  System site-packages: $sysPackagesPath"

    $targetSitePackages = Join-Path (Join-Path $PythonDir "Lib") "site-packages"
    New-Item -ItemType Directory -Path $targetSitePackages -Force | Out-Null

    Write-Host "  Copying (may take a few minutes)..."
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    robocopy $sysPackagesPath $targetSitePackages /E /NFL /NDL /NJH /NJS /NC /NS /NP /MT:8 | Out-Null
    $sw.Stop()

    $sizeGB = [math]::Round(
        (Get-ChildItem -Recurse -Path $targetSitePackages |
         Measure-Object -Property Length -Sum).Sum / 1GB, 2)
    Write-Host ("  Copied {0} GB in {1}s" -f $sizeGB, [math]::Round($sw.Elapsed.TotalSeconds, 1)) -ForegroundColor Green

    $sysDLLsPath = Join-Path (Split-Path $SystemPython) "DLLs"
    if (Test-Path $sysDLLsPath) {
        $targetDLLs = Join-Path $PythonDir "DLLs"
        New-Item -ItemType Directory -Path $targetDLLs -Force | Out-Null
        robocopy $sysDLLsPath $targetDLLs /E /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
        Write-Host "  Copied DLLs" -ForegroundColor Green
    }

    if (Test-Path $userPackagesPath) {
        Write-Host "  User site-packages: $userPackagesPath"
        robocopy $userPackagesPath $targetSitePackages /E /NFL /NDL /NJH /NJS /NC /NS /NP /MT:8 | Out-Null
        Write-Host "  Copied user site-packages" -ForegroundColor Green
    }
}

# ------------------------------------------
# Step 4: Copy application code
# ------------------------------------------
Write-Host "[4/5] Copying application code..." -ForegroundColor Yellow

New-Item -ItemType Directory -Path $DataDir -Force | Out-Null

$codeFiles = @(
    # Backend
    "server.py",
    "monitor_api.py",
    "monitor_engine.py",
    "moisture_api.py",
    "db_helpers.py",
    "db_api.py",
    "sim_api.py",
    "sim_engine.py",
    "t2_utils.py",
    # Frontend
    "app.js",
    "style.css",
    "index.html",
    "monitor.html",
    "moisture_monitor.html",
    "moisture_config.html",
    "sigma_table.html",
    "db_query.html",
    "simulator.html",
    "requirements.txt"
)

foreach ($f in $codeFiles) {
    $src = Join-Path $ScriptDir $f
    if (Test-Path $src) {
        Copy-Item -Force $src (Join-Path $AppDir $f)
        Write-Host "  v $f" -ForegroundColor DarkGray
    }
}

# Settings files go into app\data\
if ($SkipSettings) {
    Write-Host "  Skip data\ (-SkipSettings) — target machine keeps its own settings" -ForegroundColor DarkGray
    # Still ensure data\ exists with minimal stubs so the app can start on a brand-new machine
    $defaults = @{
        "config.json"         = '{"host":"0.0.0.0","port":8081,"debug":false}'
        "db_connections.json" = '[]'
        "db_history.json"     = '[]'
    }
    foreach ($entry in $defaults.GetEnumerator()) {
        $dst = Join-Path $DataDir $entry.Key
        if (-not (Test-Path $dst)) {
            [System.IO.File]::WriteAllText($dst, $entry.Value, [System.Text.UTF8Encoding]::new($false))
            Write-Host "  Created default data\$($entry.Key)" -ForegroundColor DarkGray
        }
    }
    # moisture_monitor subfolder defaults
    $moistureDir = Join-Path $DataDir "moisture_monitor"
    New-Item -ItemType Directory -Path $moistureDir -Force | Out-Null
    $moistureDefaults = @{
        "moisture_config.json" = '{"sources":[],"chart_range":{"cd":{"min":5,"max":11},"md":{"min":5,"max":11}}}'
        "profile_config.json"  = '{}'
        "md_cache.json"        = '{"config_hash":"","rolls":{}}'
    }
    foreach ($entry in $moistureDefaults.GetEnumerator()) {
        $dst = Join-Path $moistureDir $entry.Key
        if (-not (Test-Path $dst)) {
            [System.IO.File]::WriteAllText($dst, $entry.Value, [System.Text.UTF8Encoding]::new($false))
            Write-Host "  Created default data\moisture_monitor\$($entry.Key)" -ForegroundColor DarkGray
        }
    }
} else {
    # Full deploy: copy entire data\ folder from source
    $srcDataDir = Join-Path $ScriptDir "data"
    if (Test-Path $srcDataDir) {
        robocopy $srcDataDir $DataDir /E /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
        Write-Host "  v data\ (copied from source)" -ForegroundColor DarkGray
    } else {
        Write-Host "  Warning: data\ not found in source, creating defaults" -ForegroundColor Yellow
        $defaults = @{
            "config.json"          = '{"host":"0.0.0.0","port":8081,"debug":false}'
            "db_connections.json"  = '[]'
            "moisture_config.json" = '{"sources":[],"chart_range":{"cd":{"min":5,"max":11},"md":{"min":5,"max":11}}}'
            "db_history.json"      = '[]'
            "md_cache.json"        = '{"config_hash":"","rolls":{}}'
        }
        foreach ($entry in $defaults.GetEnumerator()) {
            [System.IO.File]::WriteAllText((Join-Path $DataDir $entry.Key), $entry.Value, [System.Text.UTF8Encoding]::new($false))
        }
    }
}

Write-Host "  App code copied" -ForegroundColor Green

# ------------------------------------------
# Step 5: Generate launchers and README
# ------------------------------------------
Write-Host "[5/5] Generating launchers..." -ForegroundColor Yellow

# start.bat
$enc  = [System.Text.UTF8Encoding]::new($false)  # UTF-8 without BOM
$crlf = "`r`n"

$startLines = @(
    "@echo off",
    "chcp 65001 >nul",
    "title Monitor Server",
    "echo ========================================",
    "echo   Monitor Reports Server",
    "echo ========================================",
    "if exist ""%~dp0python\python.exe"" (",
    "    set ""PYTHON=%~dp0python\python.exe""",
    "    echo [Python] Embedded Python",
    ") else (",
    "    set ""PYTHON=python""",
    "    echo [Python] System Python",
    ")",
    "pushd ""%~dp0app""",
    "echo [Start] http://localhost:8081",
    "echo ========================================",
    """%PYTHON%"" server.py",
    "echo.",
    "echo Server stopped.",
    "pause"
)
[System.IO.File]::WriteAllText(
    (Join-Path $DeployDir "start.bat"),
    ($startLines -join $crlf) + $crlf,
    $enc
)
Write-Host "  v start.bat" -ForegroundColor DarkGray

# restart.bat
$restartLines = @(
    "@echo off",
    "chcp 65001 >nul",
    "echo Stopping old Python process...",
    "taskkill /f /im python.exe >nul 2>&1",
    "timeout /t 1 /nobreak >nul",
    "echo Starting Monitor Server...",
    "if exist ""%~dp0python\python.exe"" (",
    "    pushd ""%~dp0app""",
    "    ""%~dp0python\python.exe"" server.py",
    ") else (",
    "    pushd ""%~dp0app""",
    "    python server.py",
    ")",
    "pause"
)
[System.IO.File]::WriteAllText(
    (Join-Path $DeployDir "restart.bat"),
    ($restartLines -join $crlf) + $crlf,
    $enc
)
Write-Host "  v restart.bat" -ForegroundColor DarkGray

# README.txt
$buildMode = if ($AppOnly) { "AppOnly" } elseif ($SkipSettings) { "Code+Python (no settings)" } else { "Full" }
$readmeLines = @(
    "========================================"
    "  Monitor Reports - Deploy Package"
    ("  Built: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
    ("  Mode:  " + $buildMode)
    "========================================"
    ""
    "[Structure]"
    ("  " + $OutputDir + "/")
    "    app/              Application code"
    "    app/data/         Settings files (keep these!)"
    "    python/           Embedded Python + site-packages"
    "    start.bat         Launch server (double-click)"
    "    restart.bat       Stop & restart"
    ""
    "[Fresh Deploy]"
    ("  1. Copy entire " + $OutputDir + " folder to target machine")
    "  2. Double-click start.bat"
    "  3. Open http://localhost:8081"
    ""
    "[Update Code Only (-AppOnly -SkipSettings)]"
    "  1. Stop the server on target machine"
    "  2. Overwrite app\ (NOT app\data\) with new app\ files"
    "  3. Re-run start.bat"
    ""
    "[Pages]"
    "  /              -> 超規監控    (monitor.html)"
    "  /              -> 水分 Profile 監控  (moisture_monitor.html)"
    ""
    "[Do NOT overwrite when updating]"
    "  app\data\config.json                          - port/host settings"
    "  app\data\db_connections.json                  - DB credentials"
    "  app\data\db_history.json                      - query history"
    "  app\data\moisture_monitor\moisture_config.json - 水分監控 data source config"
    "  app\data\moisture_monitor\profile_config.json  - 水分 Profile 監控設定"
    "  app\data\moisture_monitor\md_cache.json        - MD cache (safe to delete to recalculate)"
)
[System.IO.File]::WriteAllLines(
    (Join-Path $DeployDir "README.txt"),
    $readmeLines,
    $enc
)
Write-Host "  v README.txt" -ForegroundColor DarkGray

# ------------------------------------------
# Verify
# ------------------------------------------
$verifyExit = 0
if (-not $AppOnly) {
    Write-Host ""
    Write-Host "Verifying embedded Python..." -ForegroundColor Yellow
    $embPython = Join-Path $PythonDir "python.exe"
    $tmpVerify = [System.IO.Path]::GetTempFileName() + ".py"
    [System.IO.File]::WriteAllText($tmpVerify, "import flask, waitress, pyodbc; print('Core imports OK')")
    & $embPython $tmpVerify
    $verifyExit = $LASTEXITCODE
    Remove-Item $tmpVerify -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------
# Summary
# ------------------------------------------
$totalSize = (Get-ChildItem -Recurse -Path $DeployDir -ErrorAction SilentlyContinue |
              Measure-Object -Property Length -Sum).Sum
$sizeText = if ($totalSize / 1GB -ge 1) {
    ("{0:N2} GB" -f ($totalSize / 1GB))
} else {
    ("{0:N0} MB" -f ($totalSize / 1MB))
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host "  PACKAGING COMPLETE" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""
Write-Host ("  Output: " + $DeployDir) -ForegroundColor Cyan
Write-Host ("  Size:   " + $sizeText) -ForegroundColor Cyan
Write-Host ""

if ($AppOnly) {
    Write-Host "Mode: AppOnly" -ForegroundColor White
    Write-Host "  Overwrite app\ on target, then restart start.bat" -ForegroundColor White
} elseif ($verifyExit -eq 0) {
    Write-Host "Verify: PASSED" -ForegroundColor Green
    Write-Host ""
    Write-Host "Deploy steps:" -ForegroundColor White
    Write-Host ("  1. Copy " + $OutputDir + " to target machine") -ForegroundColor White
    Write-Host "  2. Double-click start.bat" -ForegroundColor White
    Write-Host "  3. Open http://localhost:8081" -ForegroundColor White
} else {
    Write-Host "Verify: FAILED (some imports missing)" -ForegroundColor Red
}
Write-Host ""

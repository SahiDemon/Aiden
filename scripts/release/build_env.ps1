# Keeps local build scratch data off the system drive.
#
# Dot-source this from a build script (". $PSScriptRoot\build_env.ps1"). It points
# TEMP/TMP and the npm, pip and PyInstaller caches at one folder, so a full C:
# drive can't break a build. Cargo's target folders already live inside the repo
# (desktop/src-tauri/target), so they follow the repo's drive.
#
# The folder is $env:AIDEN_BUILD_ROOT when set, otherwise "build-cache" at the root
# of the drive the repository lives on (for example F:\build-cache). If the repo is
# on the system drive and AIDEN_BUILD_ROOT is not set, nothing changes. CI runners
# are left alone.
#
# Changes apply to this PowerShell process and the tools it starts, not system-wide.

if ($env:CI) { return }

$__aidenRepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..\..")).Path
$__aidenBuildRoot = $env:AIDEN_BUILD_ROOT
if (-not $__aidenBuildRoot) {
    $repoDrive = [System.IO.Path]::GetPathRoot($__aidenRepoRoot)
    $systemDrive = [System.IO.Path]::GetPathRoot($env:SystemRoot)
    if ($repoDrive -ieq $systemDrive) {
        Write-Host "[BuildEnv] Repo is on the system drive and AIDEN_BUILD_ROOT is not set; using default temp and cache folders." -ForegroundColor DarkGray
        return
    }
    $__aidenBuildRoot = Join-Path $repoDrive "build-cache"
}

$__aidenDirs = [ordered]@{
    TEMP                   = "temp"
    TMP                    = "temp"
    npm_config_cache       = "npm-cache"
    PIP_CACHE_DIR          = "pip-cache"
    PYINSTALLER_CONFIG_DIR = "pyinstaller"
}
foreach ($name in $__aidenDirs.Keys) {
    $path = Join-Path $__aidenBuildRoot $__aidenDirs[$name]
    New-Item -ItemType Directory -Force -Path $path | Out-Null
    Set-Item -Path "Env:$name" -Value $path
}

Write-Host "[BuildEnv] Temp files and build caches -> $__aidenBuildRoot" -ForegroundColor DarkGray
Remove-Variable __aidenRepoRoot, __aidenDirs -ErrorAction SilentlyContinue

param(
    [switch]$SkipDashboard,
    [switch]$SkipBackend,
    [switch]$SkipTauri,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $repoRoot
. (Join-Path $PSScriptRoot "build_env.ps1")

function Resolve-Python {
    if ($PythonExe -and (Test-Path $PythonExe)) { return $PythonExe }
    foreach ($candidate in @(
        (Join-Path $repoRoot ".venv\Scripts\python.exe"),
        (Join-Path $repoRoot "venv\Scripts\python.exe"),
        $env:AIDEN_PYTHON
    )) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    throw "Could not find a Python virtual environment with PyInstaller. Pass -PythonExe or run .\install.ps1."
}

function Invoke-SecretLeakAudit {
    param([string[]]$Roots)

    Write-Host "`n[Audit] Scanning staged desktop bundle for secrets and personal files..." -ForegroundColor Cyan

    $forbiddenNames = @(
        ".env",
        "passkeys.json",
        "booster_config.json",
        "desktop_settings.json",
        "boost_session.json",
        "KNOWLEDGE.md"
    )
    $secretPatterns = @(
        "AIzaSy[0-9A-Za-z_-]{20,}",
        "gsk_[0-9A-Za-z]{20,}",
        "postgresql://[^:\s]+:[^@\s]+@",
        "rediss?://[^:\s]+:[^@\s]+@"
    )

    $violations = New-Object System.Collections.Generic.List[string]

    foreach ($root in $Roots) {
        if (-not (Test-Path $root)) { continue }
        $files = Get-ChildItem -Path $root -Recurse -File -Force
        foreach ($file in $files) {
            if ($forbiddenNames -contains $file.Name) {
                $violations.Add("Forbidden file in bundle: $($file.FullName)")
                continue
            }
            if ($file.FullName -match "\\vosk_models\\") {
                $violations.Add("Vosk model bundled unexpectedly: $($file.FullName)")
                continue
            }
            if ($file.Extension -in @(".env", ".json", ".yaml", ".yml", ".txt", ".cfg", ".ini") -and $file.Length -lt 2MB) {
                if ($file.Name -eq ".env.example") { continue }
                $content = Get-Content -LiteralPath $file.FullName -Raw -ErrorAction SilentlyContinue
                if (-not $content) { continue }
                foreach ($pattern in $secretPatterns) {
                    if ($content -match $pattern) {
                        $violations.Add("Secret pattern '$pattern' matched in $($file.FullName)")
                    }
                }
            }
        }
    }

    if ($violations.Count -gt 0) {
        Write-Host "`n[AUDIT FAILED] Secret / personal file leak detected! Aborting build:" -ForegroundColor Red
        foreach ($v in $violations) {
            Write-Host "  - $v" -ForegroundColor Red
        }
        exit 1
    }

    Write-Host "[Audit] Passed: 0 secrets, 0 personal configs, 0 Vosk models in release bundle." -ForegroundColor Green
}

# 1. Build React dashboard
if (-not $SkipDashboard) {
    Write-Host "`n[1/5] Building dashboard production bundle..." -ForegroundColor Cyan
    Push-Location (Join-Path $repoRoot "dashboard")
    try {
        if (-not (Test-Path "node_modules")) {
            npm ci --no-audit --no-fund
        }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Dashboard build failed." }
    } finally {
        Pop-Location
    }
}

# 2. Assemble desktop/dist (dashboard/build + transparent splash)
Write-Host "`n[2/5] Preparing desktop frontend & transparent splash..." -ForegroundColor Cyan
Push-Location (Join-Path $repoRoot "desktop")
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
    }
    npm run prepare-dist
    if ($LASTEXITCODE -ne 0) { throw "Desktop dist preparation failed." }
} finally {
    Pop-Location
}

# 3. Build clean PyInstaller backend sidecar
$backendDist = Join-Path $repoRoot "dist\aiden-backend"
if (-not $SkipBackend) {
    $py = Resolve-Python
    Write-Host "`n[3/5] Building clean aiden-backend sidecar with $py..." -ForegroundColor Cyan
    & $py -m PyInstaller --noconfirm --clean (Join-Path $repoRoot "packaging\AidenBackend.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller sidecar build failed." }
}

if (-not (Test-Path (Join-Path $backendDist "aiden-backend.exe"))) {
    throw "Expected sidecar not found at $backendDist\aiden-backend.exe"
}

# 4. Stage backend sidecar into desktop/src-tauri/backend and run Secret Leak Audit
Write-Host "`n[4/5] Staging sidecar and running pre-release secret audit..." -ForegroundColor Cyan
$tauriBackend = Join-Path $repoRoot "desktop\src-tauri\backend"
if (Test-Path $tauriBackend) {
    Remove-Item -LiteralPath $tauriBackend -Recurse -Force
}
Copy-Item -Path $backendDist -Destination $tauriBackend -Recurse -Force

Invoke-SecretLeakAudit -Roots @(
    $tauriBackend,
    (Join-Path $repoRoot "desktop\dist")
)

$bundledSounds = Get-ChildItem -Path (Join-Path $tauriBackend "_internal\sounds") -File -ErrorAction SilentlyContinue
if (-not $bundledSounds -or $bundledSounds.Count -eq 0) {
    throw "Required sound effects are missing from staged backend (_internal\sounds). Ensure sounds/ exists before building."
}
Write-Host "[Assets] Verified $($bundledSounds.Count) sound effects bundled in sidecar." -ForegroundColor Green

# 5. Build Tauri v2 desktop executable + NSIS installer
if (-not $SkipTauri) {
    Write-Host "`n[5/5] Building Tauri v2 desktop app & NSIS installer..." -ForegroundColor Cyan
    # The in-app updater needs a signed installer. CI passes the key in
    # TAURI_SIGNING_PRIVATE_KEY; locally we look in ~/.tauri, and without a key
    # the installer is built unsigned (it still installs, it just can't be served
    # as an auto-update).
    $tauriArgs = @()
    if (-not $env:TAURI_SIGNING_PRIVATE_KEY) {
        $keyFile = Join-Path $HOME ".tauri\aiden-updater.key"
        $pwdFile = Join-Path $HOME ".tauri\aiden-updater.password"
        if (Test-Path $keyFile) {
            $env:TAURI_SIGNING_PRIVATE_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()
            if (Test-Path $pwdFile) {
                $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = (Get-Content -LiteralPath $pwdFile -Raw).Trim()
            }
            Write-Host "[Updater] Signing with the local key in ~/.tauri." -ForegroundColor DarkGray
        } else {
            Write-Host "[Updater] No signing key found; building an unsigned installer." -ForegroundColor Yellow
            $tauriArgs = @("--config", '{"bundle":{"createUpdaterArtifacts":false}}')
        }
    }

    Push-Location (Join-Path $repoRoot "desktop")
    try {
        npx tauri build @tauriArgs
        if ($LASTEXITCODE -ne 0) { throw "Tauri build failed." }
    } finally {
        Pop-Location
    }

    $releaseOut = Join-Path $repoRoot "dist\release"
    New-Item -ItemType Directory -Force -Path $releaseOut | Out-Null

    $nsisSetup = Get-ChildItem -Path (Join-Path $repoRoot "desktop\src-tauri\target\release\bundle\nsis") -Filter "*-setup.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($nsisSetup) {
        $destInstaller = Join-Path $releaseOut "Aiden-Setup.exe"
        Copy-Item -LiteralPath $nsisSetup.FullName -Destination $destInstaller -Force
        $sizeMB = [math]::Round($nsisSetup.Length / 1MB, 1)
        Write-Host "`n=== Clean GitHub Release Installer Ready ===" -ForegroundColor Green
        Write-Host "  Installer : $destInstaller ($sizeMB MB)" -ForegroundColor Yellow
    } else {
        Write-Host "WARNING: NSIS installer not found in bundle/nsis." -ForegroundColor Yellow
    }

    $appExe = Join-Path $repoRoot "desktop\src-tauri\target\release\Aiden.exe"
    if (Test-Path $appExe) {
        Write-Host "  Desktop EXE: $appExe" -ForegroundColor DarkGray
    }
}

param(
    [switch]$Debug,
    # Opt-in: relaunch this script as Administrator (one UAC prompt) so the backend and guardian run elevated
    # and the memory cleaner works. -Debug alone never prompts for UAC.
    [switch]$Elevated
)

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($Elevated -and -not $isAdmin) {
    Write-Host "Relaunching as Administrator (one UAC prompt)..." -ForegroundColor Yellow
    $relaunch = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$($MyInvocation.MyCommand.Definition)`"")
    if ($Debug) { $relaunch += "-Debug" }
    try {
        Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $relaunch -Verb RunAs
    } catch {
        Write-Host "Administrator permission was declined; Aiden was not started. Run without -Elevated for a normal start." -ForegroundColor Red
        exit 1
    }
    exit 0
}

# Use script directory as working directory
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $ScriptDir

# The guardian and main process own the single-instance guards for their
# lifetimes. A launcher mutex can survive Ctrl+C in a persistent PowerShell
# session and block later launches even after the backend has exited.

Write-Host "Starting Aiden AI Assistant..." -ForegroundColor Cyan

# Locate python executable inside venv
$possiblePythons = @(
    Join-Path -Path $ScriptDir -ChildPath ".venv\Scripts\python.exe"
    Join-Path -Path $ScriptDir -ChildPath "venv\Scripts\python.exe"
)

$pythonPath = $possiblePythons | Where-Object { Test-Path $_ } | Select-Object -First 1

if (-not $pythonPath) {
    Write-Host "ERROR: Virtual environment python not found. Run install.ps1 first." -ForegroundColor Red
    exit 1
}

# Check .env
if (-not (Test-Path (Join-Path $ScriptDir ".env"))) {
    Write-Host "ERROR: .env file not found. Please create it from .env.example" -ForegroundColor Red
    exit 1
}

# Build dashboard if missing
$dashboardIndex = Join-Path $ScriptDir "dashboard\build\index.html"
if (-not (Test-Path $dashboardIndex)) {
    Write-Host "Building dashboard for production..." -ForegroundColor Yellow
    Push-Location (Join-Path $ScriptDir "dashboard")
    npm run build
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: Dashboard build failed (npm run build returned non-zero)." -ForegroundColor Red
        Pop-Location
        exit 1
    }
    Pop-Location
    Write-Host "[OK] Dashboard build complete" -ForegroundColor Green
}

Write-Host "Dashboard will be served from http://localhost:5000" -ForegroundColor Cyan

$guardianEntry = Join-Path $ScriptDir "src\utils\guardian.py"

if ($Debug) {
    Write-Host "Running Guardian Watchdog in DEBUG mode (console visible + auto-restart active)..." -ForegroundColor Yellow
    & $pythonPath $guardianEntry --debug
    $exitCode = $LASTEXITCODE
    Write-Host "Guardian exited with code: $exitCode" -ForegroundColor $(if ($exitCode -eq 0) { "Green" } else { "Red" })
} else {
    Write-Host "Running Guardian Watchdog in NORMAL mode (hidden background daemon + auto-restart active)..." -ForegroundColor Green
    Start-Process -FilePath $pythonPath -ArgumentList $guardianEntry -WorkingDirectory $ScriptDir -WindowStyle Hidden
    $exitCode = 0
}

exit $exitCode

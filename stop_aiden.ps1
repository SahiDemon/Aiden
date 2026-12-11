# Stop Aiden AI Assistant
# Gracefully stop all Aiden processes. If Aiden runs elevated (Admin mode) a normal shell cannot kill it,
# so ask the backend to shut itself down first and write the guardian sentinel so it is not restarted.

Write-Host "Stopping Aiden AI Assistant..." -ForegroundColor Yellow

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition

# 1. Tell the guardian not to restart the backend.
try {
    $sentinel = Join-Path $ScriptDir "src\temp\.guardian_stop"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $sentinel) | Out-Null
    New-Item -ItemType File -Force -Path $sentinel | Out-Null
} catch {
    Write-Host "Could not write the guardian stop file: $($_.Exception.Message)" -ForegroundColor DarkYellow
}

# 2. Ask the backend to exit by itself (works across the elevation boundary; local-only endpoint).
$port = 5000
$envFile = Join-Path $ScriptDir ".env"
if (Test-Path $envFile) {
    $line = Select-String -Path $envFile -Pattern '^\s*API_PORT\s*=\s*(\d+)' | Select-Object -First 1
    if ($line) { $port = [int]$line.Matches[0].Groups[1].Value }
}
# The backend serves HTTPS when key.pem exists (see src/tray/tray_app.py), so try that first and then HTTP.
# Only localhost is contacted; certificate errors are ignored for that self-signed local cert.
$shutdownRequested = $false
foreach ($scheme in @("https", "http")) {
    try {
        $uri = "${scheme}://127.0.0.1:$port/api/v1/desktop/shutdown"
        if ($scheme -eq "https" -and $PSVersionTable.PSVersion.Major -ge 6) {
            Invoke-RestMethod -Method Post -Uri $uri -TimeoutSec 3 -SkipCertificateCheck | Out-Null
        } elseif ($scheme -eq "https") {
            Add-Type -TypeDefinition 'using System.Net;using System.Security.Cryptography.X509Certificates;public class AidenTrustLocal:ICertificatePolicy{public bool CheckValidationResult(ServicePoint s,X509Certificate c,WebRequest r,int p){return true;}}' -ErrorAction SilentlyContinue
            [System.Net.ServicePointManager]::CertificatePolicy = New-Object AidenTrustLocal
            Invoke-RestMethod -Method Post -Uri $uri -TimeoutSec 3 | Out-Null
        } else {
            Invoke-RestMethod -Method Post -Uri $uri -TimeoutSec 3 | Out-Null
        }
        $shutdownRequested = $true
        break
    } catch {
        # Wrong scheme, backend not running, or endpoint unavailable: try the next one.
    }
}
if ($shutdownRequested) {
    Write-Host "Asked the backend to shut down." -ForegroundColor DarkGray
    Start-Sleep -Seconds 2
}

# 3. Stop whatever is left.
$processes = Get-Process | Where-Object { $_.Path -like "*aiden*" -or $_.CommandLine -like "*src\main.py*" }

if ($processes.Count -eq 0) {
    Write-Host "No Aiden processes found running" -ForegroundColor Green
} else {
    $denied = $false
    foreach ($proc in $processes) {
        Write-Host "Stopping process: $($proc.Name) (PID: $($proc.Id))" -ForegroundColor Yellow
        try {
            Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        } catch {
            $denied = $true
            Write-Host "  could not stop $($proc.Name): $($_.Exception.Message)" -ForegroundColor Red
        }
    }
    if ($denied) {
        Write-Host "Access denied: Aiden is running elevated (Admin mode). Run this script from an elevated PowerShell to stop it." -ForegroundColor Red
        exit 1
    }
    Write-Host "[OK] Aiden stopped" -ForegroundColor Green
}

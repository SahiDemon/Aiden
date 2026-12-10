<#
.SYNOPSIS
    Personal local migration & zero-UAC elevated startup setup for the owner's PC.
    NEVER bundled in GitHub releases. Copies your local .env, passkeys, booster config,
    Vosk models, and cloudflared binary into %APPDATA%\Aiden\.
#>
param(
    [string]$SourceRoot = "",
    [string]$InstalledExe = "",
    [switch]$Force,
    [switch]$SkipScheduledTask
)

$ErrorActionPreference = "Stop"

if (-not $SourceRoot) {
    $SourceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..\..")).Path
}

$targetDir = Join-Path $env:APPDATA "Aiden"
New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $targetDir "config") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $targetDir "logs") | Out-Null

Write-Host "Migrating personal Aiden data..." -ForegroundColor Cyan
Write-Host "  Source : $SourceRoot" -ForegroundColor DarkGray
Write-Host "  Target : $targetDir" -ForegroundColor DarkGray

function Copy-IfPresent {
    param([string]$RelSource, [string]$RelDest)
    $src = Join-Path $SourceRoot $RelSource
    $dst = Join-Path $targetDir $RelDest
    if (-not (Test-Path $src)) {
        Write-Host "  [skip] $RelSource (not present)" -ForegroundColor DarkGray
        return
    }
    if ((Test-Path $dst) -and (-not $Force)) {
        Write-Host "  [keep] $RelDest already exists (pass -Force to overwrite)" -ForegroundColor Yellow
        return
    }
    if ((Test-Path $dst) -and $Force -and (Test-Path $src -PathType Container)) {
        Remove-Item -LiteralPath $dst -Recurse -Force
    }
    $parent = Split-Path -Parent $dst
    if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
    Write-Host "  [copy] $RelSource -> $RelDest" -ForegroundColor Green
}

Copy-IfPresent ".env" ".env"
Copy-IfPresent "config\passkeys.json" "config\passkeys.json"
Copy-IfPresent "config\booster_config.json" "config\booster_config.json"
Copy-IfPresent "vosk_models" "vosk_models"
Copy-IfPresent ".local\wake-word\profile-v5.json" ".local\wake-word\profile-v5.json"
Copy-IfPresent "tools\bin\cloudflared.exe" "tools\bin\cloudflared.exe"

if (-not $SkipScheduledTask) {
    if (-not $InstalledExe) {
        foreach ($candidate in @(
            (Join-Path $env:LOCALAPPDATA "Aiden\Aiden.exe"),
            (Join-Path $env:LOCALAPPDATA "Aiden\aiden-desktop.exe"),
            (Join-Path $env:LOCALAPPDATA "Programs\Aiden\Aiden.exe"),
            (Join-Path $env:ProgramFiles "Aiden\Aiden.exe")
        )) {
            if (Test-Path $candidate) {
                $InstalledExe = $candidate
                break
            }
        }
    }

    if ($InstalledExe -and (Test-Path $InstalledExe)) {
        $isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        if ($isAdmin) {
            Write-Host "`nRegistering zero-UAC elevated logon task (AidenDesktop)..." -ForegroundColor Cyan
            $action = New-ScheduledTaskAction -Execute $InstalledExe -Argument "--background" -WorkingDirectory (Split-Path -Parent $InstalledExe)
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
            $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
            $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
            Register-ScheduledTask -TaskName "AidenDesktop" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
            Write-Host "  [ok] Scheduled task 'AidenDesktop' registered (RunLevel: Highest, launches with --background)." -ForegroundColor Green
        } else {
            Write-Host "`n[note] Run this script as Administrator to register the zero-UAC elevated 'AidenDesktop' logon task." -ForegroundColor Yellow
            Write-Host "       Data migration is already complete!" -ForegroundColor DarkGray
        }
    } else {
        Write-Host "`n[note] Installed Aiden.exe not found yet. Install Aiden-Setup.exe first, then re-run this script to register the elevated logon task." -ForegroundColor Yellow
    }
}

Write-Host "`nMigration complete! Your settings, keys, passkeys, and models live in $targetDir." -ForegroundColor Green

<#
.SYNOPSIS
  Registers (or removes) Aiden's "Admin mode": two scheduled tasks that run Aiden elevated with ONE UAC prompt
  now and none afterwards.

.DESCRIPTION
  AidenDesktop      logon trigger, runs `Aiden.exe --background` (RunLevel Highest).
  AidenDesktopOpen  no trigger, no arguments; started on demand by `schtasks /Run` so opening Aiden from the
                    Start menu or a shortcut also gets an elevated instance without a prompt. Parallel
                    instances are allowed so a second launch can hand over to the running one.

  Both use -ExecutionTimeLimit 0 (the 72 h default would kill a long-running Aiden) and run on battery.
  The old HKCU\...\Run\Aiden startup entry is removed because the logon task replaces it.
  Must run elevated; the Aiden desktop app launches it through ShellExecute "runas".

  Rejected alternative: a requireAdministrator manifest (UAC on every launch, HKCU Run entries are skipped
  at logon, and the updater relaunch gets harder).

.PARAMETER InstalledExe  Full path of the installed Aiden.exe.
.PARAMETER StartAtLogon  Enable the logon task. Without it the task is registered but disabled, so "Launch Aiden when
                 Windows starts" stays the user's choice (the Aiden toggle runs `schtasks /Change /ENABLE|/DISABLE`).
.PARAMETER Unregister    Remove both tasks (the app then re-adds its HKCU Run entry if startup is on).
#>
param(
    [string]$InstalledExe,
    [switch]$StartAtLogon,
    [switch]$Unregister
)

$ErrorActionPreference = 'Stop'
$tasks = @('AidenDesktop', 'AidenDesktopOpen')

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "[error] Run this script as Administrator (Aiden's 'Enable Admin mode' button does that for you)." -ForegroundColor Red
    exit 2
}

if ($Unregister) {
    foreach ($name in $tasks) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "[ok] Removed scheduled task '$name'." -ForegroundColor Green
        }
    }
    exit 0
}

if (-not $InstalledExe -or -not (Test-Path $InstalledExe)) {
    Write-Host "[error] -InstalledExe must point at the installed Aiden.exe." -ForegroundColor Red
    exit 3
}

$workDir = Split-Path -Parent $InstalledExe
$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest

$commonSettings = @{
    AllowStartIfOnBatteries    = $true
    DontStopIfGoingOnBatteries = $true
    ExecutionTimeLimit         = (New-TimeSpan -Seconds 0)
    StartWhenAvailable         = $true
}

# 1) Logon task (background start, tray only).
$logonAction = New-ScheduledTaskAction -Execute $InstalledExe -Argument '--background' -WorkingDirectory $workDir
$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$logonSettings = New-ScheduledTaskSettingsSet @commonSettings -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'AidenDesktop' -Action $logonAction -Trigger $logonTrigger -Principal $principal -Settings $logonSettings -Force | Out-Null
if (-not $StartAtLogon) {
    Disable-ScheduledTask -TaskName 'AidenDesktop' | Out-Null
}

# 2) On-demand task (no trigger, no args) so a normal launch can be handed to an elevated instance.
$openAction = New-ScheduledTaskAction -Execute $InstalledExe -WorkingDirectory $workDir
$openSettings = New-ScheduledTaskSettingsSet @commonSettings -MultipleInstances Parallel
Register-ScheduledTask -TaskName 'AidenDesktopOpen' -Action $openAction -Principal $principal -Settings $openSettings -Force | Out-Null

# The logon task replaces the per-user Run entry; remove it so Aiden doesn't start twice at logon
# (startup is then controlled by enabling/disabling the task).
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
if (Get-ItemProperty -Path $runKey -Name 'Aiden' -ErrorAction SilentlyContinue) {
    Remove-ItemProperty -Path $runKey -Name 'Aiden' -ErrorAction SilentlyContinue
}
# Keep Task Manager's Startup list from showing a stale "disabled" flag for the old entry.
$approved = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run'
if (Get-ItemProperty -Path $approved -Name 'Aiden' -ErrorAction SilentlyContinue) {
    Remove-ItemProperty -Path $approved -Name 'Aiden' -ErrorAction SilentlyContinue
}

$logonState = if ($StartAtLogon) { 'enabled' } else { 'disabled (startup is off)' }
Write-Host "[ok] Admin mode enabled: 'AidenDesktop' (logon, --background, $logonState) and 'AidenDesktopOpen' (on demand), RunLevel Highest." -ForegroundColor Green
exit 0

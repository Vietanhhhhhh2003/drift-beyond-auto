param(
    [switch]$EnableLocalFallback
)

$ErrorActionPreference = 'Stop'

# GitHub schedules production on hosted runners, even while this PC is off.
# A local missed trigger must not silently dispatch production when the PC starts.
if (-not $EnableLocalFallback) {
    $existing = Get-ScheduledTask -TaskName 'DriftBeyond_DailyAuto' -ErrorAction SilentlyContinue
    if ($existing) {
        Disable-ScheduledTask -InputObject $existing | Out-Null
    }
    Write-Output 'GitHub-hosted scheduling is primary. Windows fallback is disabled.'
    return
}

$gh = (Get-Command gh.exe -ErrorAction Stop).Source
$script = Join-Path $PSScriptRoot 'dispatch_daily_workflow.ps1'
$arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -GitHubCli "{1}"' -f $script, $gh
$action = New-ScheduledTaskAction -Execute (Join-Path $PSHOME 'powershell.exe') -Argument $arguments -WorkingDirectory $PSScriptRoot
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -RestartInterval (New-TimeSpan -Minutes 10) -RestartCount 3 -MultipleInstances IgnoreNew
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$task = @{
    TaskName = 'DriftBeyond_DailyAuto'
    Action = $action
    Trigger = @(
        New-ScheduledTaskTrigger -Daily -At '05:00'
        New-ScheduledTaskTrigger -Daily -At '09:15'
    )
    Settings = $settings
    Principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
    Description = 'Optional local fallback only: dispatch GitHub at 05:00 and 09:15; requires this PC to be on.'
}
Register-ScheduledTask @task -Force

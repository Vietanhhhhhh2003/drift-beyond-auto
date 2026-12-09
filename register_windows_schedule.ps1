$ErrorActionPreference = 'Stop'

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
    Description = 'Check the daily GitHub workflow at 05:00 and 09:15 and dispatch if needed.'
}
Register-ScheduledTask @task -Force

# Run this once in PowerShell to schedule silent daily auto-upload at 11:05 AM
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"& 'D:\yt-space-auto\run_daily.bat'`""
$Trigger = New-ScheduledTaskTrigger -Daily -At 11:05AM
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName "DriftBeyond_DailyAuto" -Action $Action -Trigger $Trigger -Settings $Settings -Force
Write-Host "Silent scheduled task 'DriftBeyond_DailyAuto' registered for 11:05 AM daily!"

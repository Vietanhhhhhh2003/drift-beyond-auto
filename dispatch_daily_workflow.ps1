param(
    [string]$GitHubCli = 'gh',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$repository = 'Vietanhhhhhh2003/drift-beyond-auto'
$workflow = 'daily_youtube.yml'
$logPath = Join-Path $PSScriptRoot 'daily_dispatch.log'

function Write-DispatchLog([string]$Message) {
    $entry = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'), $Message
    Add-Content -LiteralPath $logPath -Value $entry -Encoding UTF8
    Write-Output $entry
}

try {
    $vietnam = [TimeZoneInfo]::FindSystemTimeZoneById('SE Asia Standard Time')
    $today = [TimeZoneInfo]::ConvertTime([DateTimeOffset]::UtcNow, $vietnam).Date
    $midnightUtc = [TimeZoneInfo]::ConvertTimeToUtc($today, $vietnam)

    # Include yesterday's runs in case one is still publishing after midnight.
    $runsJson = & $GitHubCli run list --repo $repository --workflow $workflow --branch main --limit 15 --json databaseId,status,conclusion,createdAt
    if ($LASTEXITCODE -ne 0) { throw 'Could not check recent GitHub workflow runs.' }
    $runs = ConvertFrom-Json -InputObject ($runsJson -join '')
    foreach ($run in $runs) {
        if ($run.status -ne 'completed' -or
            ($run.conclusion -eq 'success' -and [DateTimeOffset]$run.createdAt -ge $midnightUtc)) {
            Write-DispatchLog "GitHub already has an active or successful daily run ($($run.databaseId))."
            exit 0
        }
    }

    if ($DryRun) {
        Write-DispatchLog 'Dry run. Would dispatch the daily workflow.'
        exit 0
    }
    $runUrl = & $GitHubCli workflow run $workflow --repo $repository --ref main -f force_run=false
    if ($LASTEXITCODE -ne 0) { throw 'GitHub rejected the daily workflow dispatch.' }
    Write-DispatchLog "Dispatched the daily workflow. $runUrl"
} catch {
    Write-DispatchLog $_.Exception.Message
    exit 1
}

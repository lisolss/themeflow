param(
  [string]$Root = "C:\share\trade\themeflow",
  [string]$Config = ""
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "scheduler_common.ps1")

if (-not $Config) {
  $Config = Join-Path $Root "configs\scheduler.json"
}

$payload = Read-ThemeFlowSchedulerConfig -Root $Root -Config $Config
$task = $payload.tasks.telegram_fetch
$enabled = if ($null -ne $task -and $null -ne $task.enabled) { [bool]$task.enabled } else { $true }
$taskName = if ($payload.task_prefix) { "{0}-TelegramFetch" -f [string]$payload.task_prefix } else { "ThemeFlow-TelegramFetch" }

if (-not $enabled) {
  if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
  }
  @{ status = "disabled"; task_name = $taskName } | ConvertTo-Json -Compress
  exit 0
}

$script = if ($null -ne $task -and $task.script) { [string]$task.script } else { "scripts\telegram_fetch.ps1" }
if (-not [System.IO.Path]::IsPathRooted($script)) {
  $script = Join-Path $Root $script
}
$times = Get-ThemeFlowTaskTimes -Task $task -DefaultTimes @("00:00")
$days = if ($null -ne $task -and $task.days) {
  Convert-ThemeFlowDaysOfWeek $task.days
} else {
  Convert-ThemeFlowDaysOfWeek @("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
}
$triggers = @()
foreach ($time in $times) {
  $triggers += New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At ([string]$time)
}
$action = New-ScheduledTaskAction `
  -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`"" `
  -WorkingDirectory $Root
$settings = New-ScheduledTaskSettingsSet `
  -MultipleInstances IgnoreNew `
  -StartWhenAvailable `
  -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$description = if ($null -ne $task -and $task.description) {
  [string]$task.description
} else {
  "ThemeFlow optional Telegram incremental fetch and analysis"
}
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Description $description -Force | Out-Null
@{ status = "registered"; task_name = $taskName; script = $script; times = $times; days = $days } | ConvertTo-Json -Depth 4 -Compress

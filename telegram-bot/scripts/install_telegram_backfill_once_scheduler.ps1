param(
  [string]$Root = "C:\share\trade\themeflow",
  [string]$StartAt = "",
  [string]$TaskName = "ThemeFlow-TelegramBackfillOnce",
  [int]$BatchSize = 25
)

$ErrorActionPreference = "Stop"
if ($BatchSize -le 0) { throw "BatchSize must be positive" }
$script = Join-Path $Root "scripts\telegram_backfill_all.ps1"
if (-not (Test-Path -LiteralPath $script)) { throw "Backfill script not found: $script" }
$start = if ($StartAt) { [datetime]::Parse($StartAt) } else { (Get-Date).Date.AddDays(1) }
if ($start -le (Get-Date)) { throw "StartAt must be in the future: $start" }

$action = New-ScheduledTaskAction `
  -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -ProjectRoot `"$Root`" -BatchSize $BatchSize" `
  -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Once -At $start
$settings = New-ScheduledTaskSettingsSet `
  -MultipleInstances IgnoreNew `
  -StartWhenAvailable `
  -ExecutionTimeLimit (New-TimeSpan -Hours 12)
$description = "ThemeFlow one-time historical Telegram backfill in bounded batches until empty; no notifications and no watermark reset."
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description $description -Force | Out-Null
@{
  status = "registered"
  task_name = $TaskName
  start_at = $start.ToString("o")
  batch_size = $BatchSize
  script = $script
  execution_time_limit_hours = 12
} | ConvertTo-Json -Compress

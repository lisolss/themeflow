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
$registered = @()

foreach ($spec in Get-ThemeFlowTaskSpecs $payload) {
  $task = $spec.Task
  $enabled = if ($null -ne $task -and $null -ne $task.enabled) { [bool]$task.enabled } else { $true }
  $taskName = [string]$spec.Name
  if (-not $enabled) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
      Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    continue
  }
  $script = if ($null -ne $task -and $task.script) { [string]$task.script } else { [string]$spec.DefaultScript }
  if (-not [System.IO.Path]::IsPathRooted($script)) {
    $script = Join-Path $Root $script
  }
  $times = Get-ThemeFlowTaskTimes -Task $task -DefaultTimes $spec.DefaultTimes
  $triggers = @()
  foreach ($time in $times) {
    $triggers += New-ScheduledTaskTrigger -Weekly -DaysOfWeek $spec.Days -At ([string]$time)
  }
  $action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`"" `
    -WorkingDirectory $Root
  $executionHours = if ($spec.Key -eq "second_wave_refresh") { 8 } else { 2 }
  if ($spec.Key -eq "second_wave_refresh") {
    $settings = New-ScheduledTaskSettingsSet `
      -MultipleInstances IgnoreNew `
      -StartWhenAvailable `
      -ExecutionTimeLimit (New-TimeSpan -Hours $executionHours) `
      -RestartCount 3 `
      -RestartInterval (New-TimeSpan -Minutes 1)
  }
  else {
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours $executionHours)
  }
  $description = if ($null -ne $task -and $task.description) { [string]$task.description } else { "ThemeFlow scheduled task: $($spec.Key)" }
  Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Description $description -Force | Out-Null
  $registered += $taskName
}

$registered | ConvertTo-Json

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
$queriedBy = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$rows = @()
foreach ($spec in Get-ThemeFlowTaskSpecs $payload) {
  $name = [string]$spec.Name
  try {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction Stop
  }
  catch {
    if ($_.CategoryInfo.Category -eq [System.Management.Automation.ErrorCategory]::ObjectNotFound) {
      $rows += [pscustomobject]@{ name = $name; installed = $false }
    }
    else {
      $rows += [pscustomobject]@{
        name = $name
        installed = $null
        error = $_.Exception.Message
      }
    }
    continue
  }
  if (-not $task) {
    $rows += [pscustomobject]@{ name = $name; installed = $false }
    continue
  }
  try {
    $info = Get-ScheduledTaskInfo -TaskName $name -ErrorAction Stop
    $rows += [pscustomobject]@{
      name = $name
      installed = $true
      state = [string]$task.State
      last_run_time = [string]$info.LastRunTime
      next_run_time = [string]$info.NextRunTime
      last_task_result = $info.LastTaskResult
    }
  }
  catch {
    $rows += [pscustomobject]@{
      name = $name
      installed = $true
      state = [string]$task.State
      error = $_.Exception.Message
    }
  }
}

$rows | ForEach-Object {
  $_ | Add-Member -NotePropertyName "queried_by" -NotePropertyValue $queriedBy -Force -PassThru
} | ConvertTo-Json -Depth 5



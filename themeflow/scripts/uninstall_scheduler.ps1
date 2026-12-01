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
$removed = @()
foreach ($spec in Get-ThemeFlowTaskSpecs $payload) {
  $name = [string]$spec.Name
  if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    $removed += $name
  }
}

$removed | ConvertTo-Json

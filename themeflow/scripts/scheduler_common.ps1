function Read-ThemeFlowSchedulerConfig {
  [CmdletBinding()]
  param(
    [string]$Root = "C:\share\trade\themeflow",
    [string]$Config = ""
  )

  if (-not $Config) {
    $Config = Join-Path $Root "configs\scheduler.json"
  }
  if (-not (Test-Path -LiteralPath $Config)) {
    throw "Scheduler config not found: $Config"
  }
  return Get-Content -Raw -Encoding UTF8 -LiteralPath $Config | ConvertFrom-Json
}

function Convert-ThemeFlowDaysOfWeek {
  [CmdletBinding()]
  param($Days)

  $map = @{
    "MON" = "Monday"
    "TUE" = "Tuesday"
    "WED" = "Wednesday"
    "THU" = "Thursday"
    "FRI" = "Friday"
    "SAT" = "Saturday"
    "SUN" = "Sunday"
  }
  $result = @()
  foreach ($day in @($Days)) {
    $key = [string]$day
    if ($map.ContainsKey($key.ToUpperInvariant())) {
      $result += $map[$key.ToUpperInvariant()]
    }
  }
  if ($result.Count -eq 0) {
    return @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
  }
  return $result
}

function Get-ThemeFlowTaskTimes {
  [CmdletBinding()]
  param(
    $Task,
    [array]$DefaultTimes
  )

  $interval = if ($null -ne $Task -and $Task.interval_minutes) { [int]$Task.interval_minutes } else { 0 }
  $start = if ($null -ne $Task -and $Task.start_time) { [string]$Task.start_time } else { "" }
  $end = if ($null -ne $Task -and $Task.end_time) { [string]$Task.end_time } else { "" }
  $intervalTrigger = $null -ne $Task -and [bool]$Task.interval_trigger
  if (-not $intervalTrigger -or $interval -le 0 -or -not $start -or -not $end) {
    if ($null -ne $Task -and $Task.times) { return @($Task.times) }
    return @($DefaultTimes)
  }
  $current = [TimeSpan]::Parse($start)
  $limit = [TimeSpan]::Parse($end)
  $result = @()
  while ($current -le $limit) {
    $result += $current.ToString("hh\:mm")
    $current = $current.Add([TimeSpan]::FromMinutes($interval))
  }
  return $result
}

function Get-ThemeFlowTaskSpecs {
  [CmdletBinding()]
  param($Payload)

  $prefix = if ($Payload.task_prefix) { [string]$Payload.task_prefix } else { "ThemeFlow" }
  $defaultDays = Convert-ThemeFlowDaysOfWeek $Payload.days
  $rows = @(
    @{ Key = "pre_market"; Suffix = "PreMarket"; DefaultScript = "scripts\pre_market.ps1"; DefaultTimes = @("08:50") },
    @{ Key = "intraday"; Suffix = "Intraday"; DefaultScript = "scripts\intraday.ps1"; DefaultTimes = @("09:35", "09:45", "10:00", "10:30", "11:10", "13:05", "13:30", "14:00", "14:30", "14:50") },
    @{ Key = "post_market"; Suffix = "PostMarket"; DefaultScript = "scripts\post_market.ps1"; DefaultTimes = @("15:40") },
    @{ Key = "llm_pre_review"; Suffix = "LLMPreReview"; DefaultScript = "scripts\llm_pre_review.ps1"; DefaultTimes = @("09:05", "15:55") },
    @{ Key = "tdx_server_refresh"; Suffix = "TdxServerRefresh"; DefaultScript = "scripts\tdx_server_refresh.ps1"; DefaultTimes = @("08:20", "09:20", "10:20", "11:20", "12:20", "13:20", "14:20", "15:20") },
    @{ Key = "second_wave_refresh"; Suffix = "SecondWaveRefresh"; DefaultScript = "scripts\second_wave_refresh.ps1"; DefaultTimes = @("08:30") },
    @{ Key = "telegram_fetch"; Suffix = "TelegramFetch"; DefaultScript = "scripts\telegram_fetch.ps1"; DefaultTimes = @("00:00") }
  )
  $result = @()
  foreach ($row in $rows) {
    $task = $Payload.tasks.($row.Key)
    $enabled = if ($null -ne $task -and $null -ne $task.enabled) { [bool]$task.enabled } else { $true }
    $script = if ($null -ne $task -and $task.script) { [string]$task.script } else { $row.DefaultScript }
    $times = Get-ThemeFlowTaskTimes -Task $task -DefaultTimes $row.DefaultTimes
    $days = if ($null -ne $task -and $task.days) { Convert-ThemeFlowDaysOfWeek $task.days } else { $defaultDays }
    $result += [pscustomobject]@{
      Key = $row.Key
      Name = "$prefix-$($row.Suffix)"
      Task = $task
      Enabled = $enabled
      Script = $script
      DefaultScript = $row.DefaultScript
      DefaultTimes = $row.DefaultTimes
      Times = $times
      Days = $days
    }
  }
  return $result
}

# 2026-11-27: pre_market.ps1 / post_market.ps1 (Cycle V2, 2026-11-26) call the two
# helpers below, but they were never added here, so both scheduled tasks died with
# CommandNotFoundException (0x1) before writing any log. Keep this block ASCII-only.
function Resolve-ThemeFlowRoot {
  [CmdletBinding()]
  param([string]$ProjectRoot = "")

  if ($ProjectRoot) {
    if (-not (Test-Path -LiteralPath $ProjectRoot)) {
      throw "ThemeFlow project root not found: $ProjectRoot"
    }
    return (Resolve-Path -LiteralPath $ProjectRoot).Path
  }
  # This file lives in <root>\scripts, so the parent folder is the project root.
  return (Split-Path -Parent $PSScriptRoot)
}

function Resolve-ThemeFlowPython {
  [CmdletBinding()]
  param([string]$Root = "")

  if (-not $Root) { $Root = Resolve-ThemeFlowRoot }
  # Same order as intraday.ps1 / the pre-V2 pre_market.ps1.
  $candidates = @(
    (Join-Path $Root ".venv-runtime\Scripts\python.exe"),
    "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe"
  )
  foreach ($candidate in $candidates) {
    if (Test-Path -LiteralPath $candidate) {
      return $candidate
    }
  }
  throw "ThemeFlow python not found. Tried: $($candidates -join '; ')"
}

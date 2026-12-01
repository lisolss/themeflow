param(
  [string]$Root = "C:\share\trade\themeflow",
  [string]$Config = "",
  [string]$StartTime = "08:30",
  [string]$EndTime = "16:00",
  [int]$IntervalMinutes = 5,
  [switch]$Once,
  [switch]$Force
)

$ErrorActionPreference = "Stop"
$RuntimePython = Join-Path $Root ".venv-runtime\Scripts\python.exe"
$FallbackPython = "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe"
$Python = if (Test-Path -LiteralPath $RuntimePython) { $RuntimePython } elseif (Test-Path -LiteralPath $FallbackPython) { $FallbackPython } else { "python" }
if (-not $Config) { $Config = Join-Path $Root "configs\themeflow.json" }
if ($IntervalMinutes -lt 1) { throw "IntervalMinutes must be >= 1" }

function Invoke-SecondWaveRefresh {
  $arguments = @(
    "-m", "themeflow.cli", "second-wave-refresh",
    "--project-root", $Root,
    "--config", $Config
  )
  if ($Force) { $arguments += "--force" }
  Push-Location -LiteralPath $Root
  try {
    & $Python @arguments
    if ($LASTEXITCODE -ne 0) {
      Write-Warning "second-wave-refresh exited with code $LASTEXITCODE"
    }
  }
  catch {
    Write-Warning "second-wave-refresh failed: $($_.Exception.Message)"
  }
  finally {
    Pop-Location
  }
}

if ($Once) {
  Invoke-SecondWaveRefresh
  exit 0
}

$today = Get-Date -Format "yyyy-MM-dd"
$windowStart = [datetime]::ParseExact("$today $StartTime", "yyyy-MM-dd HH:mm", [Globalization.CultureInfo]::InvariantCulture)
$windowEnd = [datetime]::ParseExact("$today $EndTime", "yyyy-MM-dd HH:mm", [Globalization.CultureInfo]::InvariantCulture)
if ($windowEnd -le $windowStart) { throw "EndTime must be after StartTime" }

$now = Get-Date
if ($now -lt $windowStart) {
  Start-Sleep -Seconds ([math]::Max(1, [int][math]::Ceiling(($windowStart - $now).TotalSeconds)))
}
if ((Get-Date) -gt $windowEnd) { exit 0 }

while ((Get-Date) -le $windowEnd) {
  Invoke-SecondWaveRefresh
  $now = Get-Date
  [double]$elapsedMinutes = ($now - $windowStart).TotalMinutes
  if ($elapsedMinutes -lt 0) { $elapsedMinutes = 0 }
  $nextSlot = $windowStart.AddMinutes(([math]::Floor($elapsedMinutes / $IntervalMinutes) + 1) * $IntervalMinutes)
  if ($nextSlot -gt $windowEnd) { break }
  Start-Sleep -Seconds ([math]::Max(1, [int][math]::Ceiling(($nextSlot - $now).TotalSeconds)))
}



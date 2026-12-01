param(
  [string]$ProjectRoot = "C:\share\trade\themeflow",
  [string]$RoutesConfig = "",
  [string]$Python = "",
  [int]$BatchSize = 25,
  [int]$MaxConsecutiveNoProgress = 3
)

$ErrorActionPreference = "Stop"
if ($BatchSize -le 0) { throw "BatchSize must be positive" }
if ($MaxConsecutiveNoProgress -le 0) { throw "MaxConsecutiveNoProgress must be positive" }
if (-not $RoutesConfig) { $RoutesConfig = Join-Path $ProjectRoot "configs\llm_routes.json" }
if (-not $Python) { $Python = Join-Path $ProjectRoot ".venv-telegram\Scripts\python.exe" }
if (-not (Test-Path -LiteralPath $Python)) { $Python = Join-Path $ProjectRoot ".venv-runtime\Scripts\python.exe" }
if (-not (Test-Path -LiteralPath $Python)) { $Python = "python" }

$dataRoot = Join-Path $ProjectRoot "data\telegram"
$lockPath = Join-Path $dataRoot "telegram_fetch.lock"
$statePath = Join-Path $dataRoot "telegram_backfill_last_run.json"
$logPath = Join-Path $dataRoot "telegram_backfill_last_run.log"
New-Item -ItemType Directory -Force -Path $dataRoot | Out-Null

$startedAt = (Get-Date).ToString("o")
$exitCode = 1
$totalAttempted = 0
$totalCompleted = 0
$totalFailed = 0
$totalDeferred = 0
$batches = @()
$errorText = ""
$previousPythonPath = $env:PYTHONPATH

function Write-BackfillState([string]$Status, [int]$ExitCode, [string]$ErrorMessage) {
  $state = [ordered]@{
    schema_version = "telegram_backfill_v2"
    status = $Status
    mode = "bounded_batches_until_empty"
    batch_size = $BatchSize
    started_at = $startedAt
    updated_at = (Get-Date).ToString("o")
    finished_at = if ($Status -eq "running") { $null } else { (Get-Date).ToString("o") }
    exit_code = $ExitCode
    attempted_count = $totalAttempted
    completed_count = $totalCompleted
    failed_count = $totalFailed
    deferred_count = $totalDeferred
    batches = $batches
    log_path = $logPath
    error = $ErrorMessage
  }
  $state | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $statePath -Encoding UTF8
}

function Read-BackfillResult([string]$Text) {
  $jsonLine = ($Text -split "`r?`n" | Where-Object { $_.Trim().StartsWith("{") } | Select-Object -Last 1)
  if (-not $jsonLine) { return $null }
  try { return $jsonLine | ConvertFrom-Json } catch { return $null }
}

try {
  Write-BackfillState "running" 0 ""
  $noProgress = 0
  while ($true) {
    $batchLockAcquired = $false
    $batchOutput = ""
    try {
      $deadline = (Get-Date).AddMinutes(60)
      while ((Test-Path -LiteralPath $lockPath) -and ((Get-Date) -lt $deadline)) {
        Start-Sleep -Seconds 30
      }
      if (Test-Path -LiteralPath $lockPath) {
        throw "shared Telegram pipeline lock was not released within 60 minutes"
      }
      New-Item -ItemType File -Path $lockPath -ErrorAction Stop | Out-Null
      $batchLockAcquired = $true

      if ($previousPythonPath) { $env:PYTHONPATH = "$ProjectRoot;$previousPythonPath" } else { $env:PYTHONPATH = $ProjectRoot }
      $batchOutput = (& $Python -m themeflow.telegram_backfill_cli `
        --project-root $ProjectRoot `
        --routes-config $RoutesConfig `
        --max-items-per-run $BatchSize 2>&1 | Out-String)
    }
    finally {
      $env:PYTHONPATH = $previousPythonPath
      if ($batchLockAcquired) { Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue }
    }

    Add-Content -LiteralPath $logPath -Value ("`n=== batch " + ($batches.Count + 1) + " " + (Get-Date).ToString("o") + " ===`n" + $batchOutput) -Encoding UTF8
    $batchResult = Read-BackfillResult $batchOutput
    if ($null -eq $batchResult) {
      throw "backfill batch output was not valid JSON"
    }
    $batchNumber = $batches.Count + 1
    $attempted = [int]$batchResult.attempted_count
    $completed = [int]$batchResult.completed_count
    $failed = [int]$batchResult.failed_count
    $deferred = [int]$batchResult.deferred_count
    $totalAttempted += $attempted
    $totalCompleted += $completed
    $totalFailed += $failed
    $totalDeferred = $deferred
    $batches += [ordered]@{
      batch = $batchNumber
      attempted_count = $attempted
      completed_count = $completed
      failed_count = $failed
      deferred_count = $deferred
      backfill_run_id = [string]$batchResult.backfill_run_id
    }

    Write-BackfillState "running" 0 ""
    if (($attempted -eq 0) -or (($deferred -eq 0) -and ($failed -eq 0))) {
      $exitCode = 0
      break
    }
    if ($completed -gt 0) { $noProgress = 0 } else { $noProgress += 1 }
    if ($noProgress -ge $MaxConsecutiveNoProgress) {
      throw "backfill stopped after $MaxConsecutiveNoProgress consecutive batches without progress"
    }
  }
}
catch {
  $errorText = $_.Exception.Message
  $exitCode = 1
}
finally {
  $env:PYTHONPATH = $previousPythonPath
  Write-BackfillState $(if ($exitCode -eq 0) { "success" } else { "failed" }) $exitCode $errorText
}

Get-Content -LiteralPath $logPath -Tail 20 -ErrorAction SilentlyContinue | Write-Output
exit $exitCode

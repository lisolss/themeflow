param(
  [string]$ProjectRoot = "C:\share\trade\themeflow",
  [string]$Config = "",
  [string]$OutputDir = "",
  [string]$StateFile = "",
  [string]$Session = "",
  [int]$MaxMessagesPerRun = 3,
  [switch]$RunWatchAnalysis = $false
)

$ErrorActionPreference = "Stop"
if (-not $Config) { $Config = Join-Path $ProjectRoot "configs\telegram_fetch.local.ini" }
if (-not $OutputDir) { $OutputDir = Join-Path $ProjectRoot "data\telegram\messages" }
if (-not $StateFile) { $StateFile = Join-Path $ProjectRoot "data\telegram\last_run_info.json" }
if (-not $Session) { $Session = Join-Path $ProjectRoot "data\telegram\session\themeflow" }
$LockPath = Join-Path $ProjectRoot "data\telegram\telegram_fetch.lock"
$Python = Join-Path $ProjectRoot ".venv-telegram\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { $Python = Join-Path $ProjectRoot ".venv-runtime\Scripts\python.exe" }

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LockPath) | Out-Null
try {
  try {
    New-Item -ItemType File -Path $LockPath -ErrorAction Stop | Out-Null
  } catch {
    Write-Output '{"status":"skipped","reason":"telegram_fetch_already_running"}'
    exit 0
  }

  & $Python (Join-Path $ProjectRoot "tools\telegram\fetch_tg.py") `
    --config $Config `
    --output-dir $OutputDir `
    --state-file $StateFile `
    --session $Session
  $fetchExit = $LASTEXITCODE
  if ($fetchExit -ne 0) { exit $fetchExit }

  if (-not $RunWatchAnalysis) {
    exit 0
  }

  $previousPythonPath = $env:PYTHONPATH
  if ($previousPythonPath) {
    $env:PYTHONPATH = "$ProjectRoot;$previousPythonPath"
  } else {
    $env:PYTHONPATH = $ProjectRoot
  }
  & $Python -m themeflow.telegram_watch_cli `
    --project-root $ProjectRoot `
    --routes-config (Join-Path $ProjectRoot "configs\llm_routes.json") `
    --max-messages-per-run $MaxMessagesPerRun
  $analysisExit = $LASTEXITCODE
  $env:PYTHONPATH = $previousPythonPath
  exit $analysisExit
} finally {
  Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
}
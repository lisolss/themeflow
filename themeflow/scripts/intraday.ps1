$ErrorActionPreference = "Stop"

$Root = "C:\share\trade\themeflow"

# Single-instance mutex. Pre-market / intraday runs once took 70+ minutes, far
# beyond the slot spacing, so slots would overlap and write the same JSONL
# ledgers concurrently. When another instance is running this script yields
# quietly (Task Scheduler treats the exit as success).
# NOTE: keep this file ASCII-only -- Task Scheduler runs it via powershell.exe
# (Windows PowerShell 5.1), which misparses BOM-less UTF-8 with non-ASCII text.
. (Join-Path $PSScriptRoot "_runtime_lock.ps1")
$Lock = Enter-ThemeFlowLock -Root $Root -Name "intraday"
if ($null -eq $Lock) { exit 0 }

$RuntimePython = Join-Path $Root ".venv-runtime\Scripts\python.exe"
$Python = if (Test-Path $RuntimePython) { $RuntimePython } else { "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe" }
$Reports = Join-Path $Root "reports"
$ColdStartDeduped = Join-Path $Reports "cold_start\all_summary_deduped.json"
$ColdStart = Join-Path $Reports "cold_start\all_summary.json"
if (Test-Path $ColdStartDeduped) {
  $ColdStart = $ColdStartDeduped
}
$StateRoot = Join-Path $Root "data\state"
$SlotDir = Join-Path $Reports ("intraday\" + (Get-Date -Format "yyyy-MM-dd") + "\" + (Get-Date -Format "HH-mm"))
New-Item -ItemType Directory -Force -Path $SlotDir | Out-Null
$IntradayQuotes = Join-Path $SlotDir "intraday_quotes.json"

Push-Location $Root
try {
  & $Python -m themeflow.cli capital-snapshot `
    --config (Join-Path $Root "configs\themeflow.json") `
    --input-summary $ColdStart `
    --state-root $StateRoot `
    --max-codes 0 `
    --batch-size 80 `
    --quote-provider pytdx `
    --max-workers 8 `
    --output $IntradayQuotes

  # Opportunity tracking is additive; a failure must not stop the existing chain.
  & $Python -m themeflow.opportunity_runtime_cli `
    --project-root $Root `
    --config (Join-Path $Root "configs\themeflow.json") `
    --phase intraday `
    --intraday-quotes $IntradayQuotes `
    --output (Join-Path $SlotDir "opportunity_runtime_intraday.json")
  if ($LASTEXITCODE -ne 0) {
    Write-Warning "opportunity runtime intraday failed; existing main chain continues"
  }

  & $Python -m themeflow.cli evaluate `
    --phase intraday `
    --config (Join-Path $Root "configs\themeflow.json") `
    --input-summary $ColdStart `
    --intraday-quotes-json $IntradayQuotes `
    --state-root $StateRoot `
    --output (Join-Path $SlotDir "snapshot.json") `
    --report-md (Join-Path $SlotDir "report.md") `
    --telegram-dry-run-output (Join-Path $SlotDir "telegram.jsonl") `
    --signals-jsonl (Join-Path $SlotDir "signals.jsonl")
}
finally {
  Pop-Location
  Exit-ThemeFlowLock -Lock $Lock
}

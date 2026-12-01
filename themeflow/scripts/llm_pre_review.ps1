$ErrorActionPreference = "Stop"

$Root = "C:\share\trade\themeflow"
$RuntimePython = Join-Path $Root ".venv-runtime\Scripts\python.exe"
$Python = if (Test-Path $RuntimePython) { $RuntimePython } else { "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe" }
$OutputDir = Join-Path $Root "reports\gui"
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

Push-Location $Root
try {
  & $Python -m themeflow.cli llm-pre-review `
    --project-root $Root `
    --config (Join-Path $Root "configs\themeflow.json") `
    --limit 20 `
    --source scheduler `
    --output (Join-Path $OutputDir "llm_pre_review_latest.json")
}
finally {
  Pop-Location
}

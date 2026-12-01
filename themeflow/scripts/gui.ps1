$ErrorActionPreference = "Stop"
$ProjectRoot = "C:\share\trade\themeflow"
$RuntimePython = Join-Path $ProjectRoot ".venv-runtime\Scripts\python.exe"
$Python = if (Test-Path $RuntimePython) { $RuntimePython } else { "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe" }

Set-Location $ProjectRoot
& $Python -m themeflow.cli gui `
  --project-root $ProjectRoot `
  --config "$ProjectRoot\configs\themeflow.json" `
  --host 127.0.0.1 `
  --port 8765

$ErrorActionPreference = "Stop"

$ProjectRoot = "C:\share\trade\themeflow"
$RuntimePython = Join-Path $ProjectRoot ".venv-runtime\Scripts\python.exe"
$FallbackPython = "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe"

if (Test-Path -LiteralPath $RuntimePython) {
    $Python = $RuntimePython
} elseif (Test-Path -LiteralPath $FallbackPython) {
    $Python = $FallbackPython
} else {
    $Python = "python"
}

Set-Location -LiteralPath $ProjectRoot

Write-Host "Starting ThemeFlow GUI..."
Write-Host "URL: http://127.0.0.1:8765/"
Write-Host "Python: $Python"
Write-Host ""

& $Python -m themeflow.cli gui `
  --project-root $ProjectRoot `
  --config "$ProjectRoot\configs\themeflow.json" `
  --host 127.0.0.1 `
  --port 8765

if ($LASTEXITCODE -ne 0) {
    throw "ThemeFlow GUI exited with code $LASTEXITCODE"
}


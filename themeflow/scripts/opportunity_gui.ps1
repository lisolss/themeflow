param(
  [string]$ProjectRoot = "C:\share\trade\themeflow",
  [string]$BindHost = "127.0.0.1",
  [int]$Port = 8766,
  [string]$RoutesConfig = ""
)

$ErrorActionPreference = "Stop"
$python = Join-Path $ProjectRoot ".venv-runtime\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { $python = Join-Path $ProjectRoot ".venv-telegram\Scripts\python.exe" }
if (-not (Test-Path -LiteralPath $python)) { $python = "python" }
$oldPath = $env:PYTHONPATH
if ($oldPath) { $env:PYTHONPATH = "$ProjectRoot;$oldPath" } else { $env:PYTHONPATH = $ProjectRoot }
try {
  $args = @("-m", "themeflow.opportunity_gui_cli", "--project-root", $ProjectRoot, "--host", $BindHost, "--port", "$Port")
  if ($RoutesConfig) { $args += @("--routes-config", $RoutesConfig) }
  & $python @args
  exit $LASTEXITCODE
}
finally {
  $env:PYTHONPATH = $oldPath
}

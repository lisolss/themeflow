param(
    [string]$ProjectRoot = "",
    [string]$ConfigPath = "",
    [string]$Date = "",
    [switch]$WithWeeklyDelta
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "scheduler_common.ps1")

$Root = Resolve-ThemeFlowRoot $ProjectRoot
$ResolvedConfig = if ($ConfigPath) { $ConfigPath } else { Join-Path $Root "configs\themeflow.json" }
$TargetDate = if ($Date) { $Date } else { Get-Date -Format "yyyy-MM-dd" }
$Python = Resolve-ThemeFlowPython $Root
$LogsDir = Join-Path $Root "data\logs\scheduler"
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
$LogPath = Join-Path $LogsDir ("pre_market_{0}.log" -f $TargetDate)

$cliArgs = @(
    "-X", "utf8", "-m", "themeflow.cycle_cli", "run-daily",
    "--project-root", $Root,
    "--config", $ResolvedConfig,
    "--phase", "pre_market"
)
if ($WithWeeklyDelta) {
    $cliArgs += "--with-weekly-delta"
}

& $Python @cliArgs *>> $LogPath
exit $LASTEXITCODE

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
$LogPath = Join-Path $LogsDir ("post_market_{0}.log" -f $TargetDate)

& $Python -X utf8 -m themeflow.cycle_cli sync-bars --project-root $Root --config $ResolvedConfig *>> $LogPath
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$cliArgs = @(
    "-X", "utf8", "-m", "themeflow.cycle_cli", "run-daily",
    "--project-root", $Root,
    "--config", $ResolvedConfig,
    "--phase", "post_market"
)
if ($WithWeeklyDelta) {
    $cliArgs += "--with-weekly-delta"
} else {
    $cliArgs += "--with-weekly-delta-auto"
}

& $Python @cliArgs *>> $LogPath
exit $LASTEXITCODE

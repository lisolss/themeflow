<#
.SYNOPSIS
    列出所有 ThemeFlow 代码快照。

.EXAMPLE
    .\scripts\list_snapshots.ps1
#>
[CmdletBinding()]
param(
    [string]$BackupRoot = 'D:\share\trade_themeflow_backups'
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $BackupRoot)) {
    Write-Host "尚无快照目录：$BackupRoot" -ForegroundColor Yellow
    Write-Host "创建第一条快照：.\scripts\backup_snapshot.ps1 -Label baseline"
    exit 0
}

$snaps = Get-ChildItem -LiteralPath $BackupRoot -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName 'MANIFEST.json') } |
    Sort-Object Name -Descending

if (-not $snaps) {
    Write-Host "目录存在但没有有效快照：$BackupRoot" -ForegroundColor Yellow
    exit 0
}

Write-Host "ThemeFlow 代码快照（新 -> 旧）" -ForegroundColor Cyan
Write-Host "根目录：$BackupRoot"
Write-Host ""

$rows = foreach ($s in $snaps) {
    $m = Get-Content -LiteralPath (Join-Path $s.FullName 'MANIFEST.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $pkg = Join-Path $s.FullName 'payload.tar.gz'
    [pscustomobject]@{
        快照     = $m.snapshot_name
        标签     = $m.label
        创建时间 = ([datetime]$m.created_at).ToString('yyyy-MM-dd HH:mm:ss')
        文件数   = $m.code_file_count
        体积MB   = [math]::Round($m.code_bytes / 1MB, 2)
        包MB     = if (Test-Path $pkg) { [math]::Round((Get-Item $pkg).Length / 1MB, 2) } else { 0 }
        含状态   = $m.state_file_count
        gitHEAD  = if ($m.git_head) { $m.git_head.Substring(0, [Math]::Min(8, $m.git_head.Length)) } else { '-' }
    }
}
$rows | Format-Table -AutoSize

$totalMB = [math]::Round((Get-ChildItem -LiteralPath $BackupRoot -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 2)
Write-Host "$($snaps.Count) 条快照，合计占用 $totalMB MB"
Write-Host ""
Write-Host "回滚到最新 : .\scripts\rollback_snapshot.ps1 -Snapshot latest -DryRun"
Write-Host "回滚到指定 : .\scripts\rollback_snapshot.ps1 -Snapshot <快照名>"
Write-Host "新建快照   : .\scripts\backup_snapshot.ps1 -Label <标签>"

<#
.SYNOPSIS
    为 C:\share\trade\themeflow 建立可一键回滚的代码快照。

.DESCRIPTION
    只归档「代码 + 配置 + 文档 + 脚本」（约 3 MB）。刻意排除可再生的
    大体积目录：reports\（21 GB）、data\（877 MB）、.venv-*、__pycache__。

    每条快照包含：
      payload\            代码树原样副本（路径与项目根一致，便于直接覆盖还原）
      state\              运行时状态参考副本（不随 -RestoreState 之外的场景还原）
      MANIFEST.json       路径、时间、git HEAD、文件数、体积、内容哈希
      MANIFEST.sha256     payload 内每个文件的 SHA256，用于完整性核对

    回滚用 .\scripts\rollback_snapshot.ps1。

.PARAMETER Label
    快照标签，便于识别。默认 auto。

.PARAMETER BackupRoot
    快照存放根目录。默认 D:\share\trade_themeflow_backups。

.PARAMETER Note
    附加说明，写入 MANIFEST。

.EXAMPLE
    .\scripts\backup_snapshot.ps1 -Label baseline-before-phase1 -Note "阶段一开工前的基线"

.EXAMPLE
    .\scripts\backup_snapshot.ps1 -Label after-phase1
#>
[CmdletBinding()]
param(
    [string]$Label = 'auto',
    [string]$BackupRoot = 'D:\share\trade_themeflow_backups',
    [string]$Note = ''
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$SafeLabel = ($Label -replace '[^\w\-]', '_')
$SnapshotName = "snap_${Stamp}_${SafeLabel}"
$SnapshotDir = Join-Path $BackupRoot $SnapshotName
$StageDir = Join-Path $env:TEMP "themeflow_snap_$Stamp"
$Payload = Join-Path $StageDir 'payload'

# 归档范围：代码 / 配置 / 文档 / 脚本。顺序无关，逐项复制。
$CodePaths = @(
    'themeflow', 'tests', 'scripts', 'configs', 'docs', 'tools',
    'README.md', '.gitignore', 'Start-ThemeFlow.ps1', 'full_test_failfast.log'
)

# 运行时状态：只作「已知良好参考」备份，回滚默认不动它们（见 rollback 脚本）。
# 这些文件只增不减，盲目还原会丢掉之后累积的观测/验证记录。
$StatePaths = @(
    'data\opportunity\watch_registry.json',
    'data\opportunity\playbook_versions.jsonl',
    'data\opportunity\source_watermarks.json',
    'data\opportunity\pending_verifications.json',
    'data\opportunity\notifications.jsonl',
    'data\state\themes_current.json'
)

function Get-GitHead {
    $git = 'C:\Program Files\Git\cmd\git.exe'
    if (-not (Test-Path $git)) { return $null }
    try {
        $out = & $git -C $ProjectRoot rev-parse HEAD 2>$null
        if ($LASTEXITCODE -eq 0) { return $out.Trim() }
    } catch { }
    return $null
}

Write-Host "ThemeFlow 快照创建" -ForegroundColor Cyan
Write-Host "  项目根   : $ProjectRoot"
Write-Host "  快照目标 : $SnapshotDir"
Write-Host ""

if (Test-Path $SnapshotDir) { throw "快照目录已存在：$SnapshotDir" }
New-Item -ItemType Directory -Force -Path $Payload | Out-Null
New-Item -ItemType Directory -Force -Path $SnapshotDir | Out-Null

# ---------- 1. 复制代码树（保持相对路径） ----------
$copiedFiles = 0
$copiedBytes = 0L
foreach ($rel in $CodePaths) {
    $src = Join-Path $ProjectRoot $rel
    if (-not (Test-Path -LiteralPath $src)) {
        Write-Warning "跳过（不存在）：$rel"
        continue
    }
    $dst = Join-Path $Payload $rel
    if ((Get-Item -LiteralPath $src).PSIsContainer) {
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
        # robocopy 比 Copy-Item 快且能排除目录；用它同步目录树
        $null = robocopy $src $dst /E /NFL /NDL /NJH /NJS /NP `
            /XD '__pycache__' '.pytest_cache' '.git' `
            /XF '*.pyc' '*.pyo'
        if ($LASTEXITCODE -ge 8) { throw "robocopy 失败（$LASTEXITCODE）：$rel" }
    } else {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $src -Destination $dst -Force
    }
}
$codeFiles = Get-ChildItem -LiteralPath $Payload -Recurse -File -Force
$copiedFiles = $codeFiles.Count
$copiedBytes = ($codeFiles | Measure-Object Length -Sum).Sum
Write-Host "  [1/4] 代码树已复制 : $copiedFiles 个文件 / $([math]::Round($copiedBytes/1MB,2)) MB"

# ---------- 2. 复制运行时状态参考 ----------
$stateDir = Join-Path $SnapshotDir 'state'
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
$stateCount = 0
$stateBytes = 0L
foreach ($rel in $StatePaths) {
    $src = Join-Path $ProjectRoot $rel
    if (-not (Test-Path -LiteralPath $src)) { continue }
    $name = ($rel -replace '[\\/]', '__')
    Copy-Item -LiteralPath $src -Destination (Join-Path $stateDir $name) -Force
    $stateCount++
    $stateBytes += (Get-Item -LiteralPath $src).Length
}
Write-Host "  [2/4] 运行时状态参考 : $stateCount 个文件 / $([math]::Round($stateBytes/1MB,2)) MB"

# ---------- 3. 写 MANIFEST ----------
$hashes = foreach ($f in $codeFiles) {
    $relPath = $f.FullName.Substring($Payload.Length).TrimStart('\') -replace '\\', '/'
    [pscustomobject]@{
        path   = $relPath
        sha256 = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
        bytes  = $f.Length
    }
}
$hashes | Sort-Object path | ForEach-Object { "{0}  {1}" -f $_.sha256, $_.path } |
    Set-Content -LiteralPath (Join-Path $SnapshotDir 'MANIFEST.sha256') -Encoding UTF8

$manifest = [ordered]@{
    snapshot_name    = $SnapshotName
    label            = $Label
    note             = $Note
    created_at       = (Get-Date).ToString('o')
    project_root     = $ProjectRoot
    git_head         = Get-GitHead
    code_paths       = $CodePaths
    state_paths      = $StatePaths
    code_file_count  = $copiedFiles
    code_bytes       = $copiedBytes
    state_file_count = $stateCount
    state_bytes      = $stateBytes
    excludes         = @('reports/', 'data/ (除 state 白名单)', '.venv-runtime/', '.venv-telegram/', '__pycache__/', '.pytest_cache/')
}
$manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $SnapshotDir 'MANIFEST.json') -Encoding UTF8
Write-Host "  [3/4] MANIFEST 已写入（含 $copiedFiles 条 SHA256）"

# ---------- 4. 压缩 payload ----------
$archive = Join-Path $SnapshotDir 'payload.tar.gz'
& tar -czf $archive -C $Payload .
if ($LASTEXITCODE -ne 0) { throw "tar 打包失败（$LASTEXITCODE）" }
Write-Host "  [4/4] 已打包 : payload.tar.gz ($([math]::Round((Get-Item $archive).Length/1MB,2)) MB)"

Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "快照完成：$SnapshotDir" -ForegroundColor Green
Write-Host "回滚命令：.\scripts\rollback_snapshot.ps1 -Snapshot '$SnapshotName'"
Write-Host "查看列表：.\scripts\list_snapshots.ps1"

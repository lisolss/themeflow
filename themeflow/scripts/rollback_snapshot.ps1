<#
.SYNOPSIS
    一键把 C:\share\trade\themeflow 的代码回滚到指定快照。

.DESCRIPTION
    默认行为（安全）：
      1. 回滚前自动为「当前状态」再存一条 pre-rollback 快照（可用 -SkipSafetyBackup 关闭）
      2. 检查是否有 ThemeFlow 计划任务正在运行，运行中则拒绝执行（可用 -Force 覆盖）
      3. 只还原代码树；**不动** data\ 与 reports\
      4. 还原后按 MANIFEST.sha256 校验完整性，并列出被删除的多余文件

    运行时状态（watch_registry.json 等）默认不还原 —— 它们只增不减，
    盲目回退会丢掉之后累积的观测与验证记录。确需还原时显式加 -RestoreState，
    且会先备份当前状态到 data\_state_rollback_<时间戳>\。

    计划任务不常驻，且脚本每次都是新进程读取代码，
    因此回滚代码后下一次计划任务执行即生效，无需重启任何服务。

.PARAMETER Snapshot
    快照目录名或绝对路径；也可用 latest 表示最新一条。

.PARAMETER IncludeState
    连同运行时状态一起还原（危险，默认关闭）。

.PARAMETER SkipSafetyBackup
    跳过回滚前的自动安全快照（不推荐）。

.PARAMETER Force
    有 ThemeFlow 计划任务正在运行时仍然继续。

.PARAMETER DryRun
    只打印将要执行的动作，不实际修改任何文件。

.EXAMPLE
    .\scripts\rollback_snapshot.ps1 -Snapshot latest -DryRun

.EXAMPLE
    .\scripts\rollback_snapshot.ps1 -Snapshot snap_20260925_101500_baseline-before-phase1
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Snapshot,
    [string]$BackupRoot = 'D:\share\trade_themeflow_backups',
    [switch]$IncludeState,
    [switch]$SkipSafetyBackup,
    [switch]$Force,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Git = 'C:\Program Files\Git\cmd\git.exe'

function Step($n, $msg) { Write-Host "  [$n] $msg" }

# ---------- 解析快照 ----------
if ($Snapshot -eq 'latest') {
    $candidate = Get-ChildItem -LiteralPath $BackupRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName 'MANIFEST.json') } |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $candidate) { throw "在 $BackupRoot 下找不到任何快照" }
    $SnapshotDir = $candidate.FullName
} elseif (Test-Path -LiteralPath $Snapshot) {
    $SnapshotDir = (Resolve-Path -LiteralPath $Snapshot).Path
} else {
    $SnapshotDir = Join-Path $BackupRoot $Snapshot
    if (-not (Test-Path -LiteralPath $SnapshotDir)) { throw "快照不存在：$SnapshotDir" }
}

$manifestPath = Join-Path $SnapshotDir 'MANIFEST.json'
if (-not (Test-Path -LiteralPath $manifestPath)) { throw "快照缺少 MANIFEST.json：$SnapshotDir" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$archive = Join-Path $SnapshotDir 'payload.tar.gz'
if (-not (Test-Path -LiteralPath $archive)) { throw "快照缺少 payload.tar.gz：$SnapshotDir" }

Write-Host "ThemeFlow 代码回滚" -ForegroundColor Cyan
Write-Host "  项目根   : $ProjectRoot"
Write-Host "  快照     : $SnapshotDir"
Write-Host "  快照时间 : $($manifest.created_at)"
Write-Host "  快照标签 : $($manifest.label)"
Write-Host "  文件数   : $($manifest.code_file_count)  体积: $([math]::Round($manifest.code_bytes/1MB,2)) MB"
if ($IncludeState) { Write-Host "  含状态还原: 是（$($manifest.state_file_count) 个文件）" -ForegroundColor Yellow }
Write-Host ""

# ---------- 1. 计划任务运行检查 ----------
Step '1/6' '检查 ThemeFlow 计划任务是否正在运行…'
$running = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -match 'themeflow\\scripts\\' }
if ($running) {
    Write-Host "      发现 $($running.Count) 个正在运行的 ThemeFlow 脚本进程：" -ForegroundColor Yellow
    $running | ForEach-Object { Write-Host "        PID $($_.ProcessId)" }
    if (-not $Force) {
        throw "有 ThemeFlow 任务正在运行，已中止。等它结束后重试，或加 -Force 强制继续。"
    }
    Write-Host "      -Force 已指定，继续。" -ForegroundColor Yellow
} else {
    Write-Host "      无运行中的 ThemeFlow 任务"
}

if ($DryRun) {
    Write-Host ""
    Write-Host "DRY RUN —— 以下动作不会真正执行" -ForegroundColor Yellow
}

# ---------- 2. 回滚前安全快照 ----------
Step '2/6' '回滚前安全快照…'
if ($SkipSafetyBackup) {
    Write-Host "      已跳过（-SkipSafetyBackup）" -ForegroundColor Yellow
} elseif ($DryRun) {
    Write-Host "      [dry-run] 将执行 backup_snapshot.ps1 -Label pre-rollback"
} else {
    & (Join-Path $PSScriptRoot 'backup_snapshot.ps1') -Label 'pre-rollback' -BackupRoot $BackupRoot `
        -Note "自动创建：回滚到 $($manifest.snapshot_name) 之前的状态"
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne $null) { throw '安全快照创建失败，已中止回滚' }
}

# ---------- 3. 解包到临时目录 ----------
Step '3/6' '解包快照…'
$extractDir = Join-Path $env:TEMP ("themeflow_rollback_" + (Get-Date -Format 'yyyyMMdd_HHmmss'))
if (Test-Path -LiteralPath $extractDir) { Remove-Item -LiteralPath $extractDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
if ($DryRun) {
    Write-Host "      [dry-run] 将解包到 $extractDir"
} else {
    & tar -xzf $archive -C $extractDir
    if ($LASTEXITCODE -ne 0) { throw "解包失败（$LASTEXITCODE）" }
    Write-Host "      已解包到 $extractDir"
}

# ---------- 4. 校验快照完整性 ----------
Step '4/6' '校验快照完整性（SHA256）…'
if ($DryRun) {
    Write-Host "      [dry-run] 将按 MANIFEST.sha256 校验"
    $mismatch = 0
} else {
    $expected = @{}
    foreach ($line in Get-Content -LiteralPath (Join-Path $SnapshotDir 'MANIFEST.sha256') -Encoding UTF8) {
        if ($line -match '^([0-9A-Fa-f]{64})\s\s(.+)$') { $expected[$Matches[2]] = $Matches[1].ToUpper() }
    }
    $mismatch = 0
    foreach ($rel in $expected.Keys) {
        $f = Join-Path $extractDir ($rel -replace '/', '\')
        if (-not (Test-Path -LiteralPath $f)) { Write-Warning "缺失：$rel"; $mismatch++; continue }
        $actual = (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash
        if ($actual -ne $expected[$rel]) { Write-Warning "哈希不符：$rel"; $mismatch++ }
    }
    if ($mismatch -gt 0) { throw "快照校验失败（$mismatch 处不符），已中止回滚以避免半还原状态" }
    Write-Host "      $($expected.Count) 个文件全部校验通过"
}

# ---------- 5. 还原代码（先删多余文件，再覆盖） ----------
Step '5/6' '还原代码树…'
$codePaths = @($manifest.code_paths)

# 5a. 快照里不存在的「新增文件」需删除，否则回滚不彻底
$snapshotFiles = @{}
if (-not $DryRun) {
    Get-ChildItem -LiteralPath $extractDir -Recurse -File -Force | ForEach-Object {
        $snapshotFiles[$_.FullName.Substring($extractDir.Length).TrimStart('\').ToLower()] = $true
    }
}
$toDelete = @()
foreach ($rel in $codePaths) {
    $cur = Join-Path $ProjectRoot $rel
    if (-not (Test-Path -LiteralPath $cur)) { continue }
    $items = if ((Get-Item -LiteralPath $cur).PSIsContainer) {
        Get-ChildItem -LiteralPath $cur -Recurse -File -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -notmatch '\\(__pycache__|\.pytest_cache)\\' -and $_.Extension -notin @('.pyc', '.pyo') }
    } else { Get-Item -LiteralPath $cur }
    foreach ($f in $items) {
        $relKey = $f.FullName.Substring($ProjectRoot.Length).TrimStart('\').ToLower()
        if (-not $snapshotFiles.ContainsKey($relKey)) { $toDelete += $f.FullName }
    }
}
if ($toDelete.Count -gt 0) {
    Write-Host "      将删除 $($toDelete.Count) 个快照中不存在的文件："
    $toDelete | ForEach-Object { Write-Host "        - $($_.Substring($ProjectRoot.Length).TrimStart('\'))" }
    if (-not $DryRun) { $toDelete | ForEach-Object { Remove-Item -LiteralPath $_ -Force } }
} else {
    Write-Host "      无多余文件需要删除"
}

# 5b. 覆盖还原
foreach ($rel in $codePaths) {
    $src = Join-Path $extractDir $rel
    if (-not (Test-Path -LiteralPath $src)) { continue }
    $dst = Join-Path $ProjectRoot $rel
    if ($DryRun) { Write-Host "      [dry-run] 还原 $rel"; continue }
    if ((Get-Item -LiteralPath $src).PSIsContainer) {
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
        $null = robocopy $src $dst /E /NFL /NDL /NJH /NJS /NP
        if ($LASTEXITCODE -ge 8) { throw "robocopy 还原失败（$LASTEXITCODE）：$rel" }
    } else {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $src -Destination $dst -Force
    }
}
if (-not $DryRun) { Write-Host "      代码树已还原" }

# ---------- 6. 可选：还原运行时状态 ----------
Step '6/6' '运行时状态…'
if (-not $IncludeState) {
    Write-Host "      未还原（默认）。data\ 与 reports\ 保持现状。" -ForegroundColor Green
    Write-Host "      如需一并还原请加 -IncludeState（会先备份当前状态）。"
} else {
    $stateSrc = Join-Path $SnapshotDir 'state'
    if (-not (Test-Path -LiteralPath $stateSrc)) {
        Write-Warning "快照内没有 state\ 目录，跳过"
    } else {
        $stateBackup = Join-Path $ProjectRoot ("data\_state_rollback_" + (Get-Date -Format 'yyyyMMdd_HHmmss'))
        Write-Host "      当前状态先备份到：$stateBackup"
        if (-not $DryRun) { New-Item -ItemType Directory -Force -Path $stateBackup | Out-Null }
        Get-ChildItem -LiteralPath $stateSrc -File | ForEach-Object {
            $rel = $_.Name -replace '__', '\'
            $target = Join-Path $ProjectRoot $rel
            if (Test-Path -LiteralPath $target) {
                if (-not $DryRun) { Copy-Item -LiteralPath $target -Destination (Join-Path $stateBackup $_.Name) -Force }
            }
            if ($DryRun) { Write-Host "      [dry-run] 还原状态 $rel" }
            else {
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
                Copy-Item -LiteralPath $_.FullName -Destination $target -Force
                Write-Host "      已还原 $rel"
            }
        }
    }
}

if (-not $DryRun) { Remove-Item -LiteralPath $extractDir -Recurse -Force -ErrorAction SilentlyContinue }

# ---------- 结果 ----------
Write-Host ""
if ($DryRun) {
    Write-Host "DRY RUN 结束 —— 未修改任何文件" -ForegroundColor Yellow
    exit 0
}
Write-Host "回滚完成，已回到快照 $($manifest.snapshot_name)" -ForegroundColor Green
if (Test-Path $Git) {
    $now = & $Git -C $ProjectRoot status --short 2>$null
    Write-Host ""
    Write-Host "当前 git 工作区状态（非空属正常，表示快照后有改动）："
    if ($now) { $now | Select-Object -First 30 | ForEach-Object { Write-Host "  $_" } } else { Write-Host "  (干净)" }
}
Write-Host ""
Write-Host "提示：计划任务是新进程执行，无需重启即生效。"

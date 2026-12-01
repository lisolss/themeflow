# Single-instance mutex helper for pre_market.ps1 / intraday.ps1.
#
# IMPORTANT: this file MUST stay ASCII-only. Windows Task Scheduler runs these
# scripts with `powershell.exe` (Windows PowerShell 5.1), which decodes a
# BOM-less UTF-8 file as the system ANSI code page. Any non-ASCII character
# (e.g. Chinese comments) then produces a parser error and the whole script
# exits with code 1 -- which is exactly how ThemeFlow-PreMarket / -Intraday
# failed on 2026-10-23 morning. Keep every .ps1 in this folder ASCII-only.
#
# Why a mutex is needed at all:
#   Before the performance work a single pre-market run took ~69 minutes and a
#   single intraday run ~75 minutes, far longer than the slot spacing. Windows
#   Task Scheduler then refuses to start the next slot (0x8004131F) or, if
#   forced, two processes would write the same JSONL ledgers concurrently.
#
# Design: an exclusive file handle (FileShare.None) instead of "read PID and
# probe the process". The OS releases the handle when the process dies for any
# reason (normal exit, exception, kill), so no stale lock ever needs manual
# cleanup. The PID is written only for diagnostics.
#
# Usage:
#   . (Join-Path $PSScriptRoot "_runtime_lock.ps1")
#   $lock = Enter-ThemeFlowLock -Root $Root -Name "intraday"
#   if (-not $lock) { exit 0 }      # another instance is running: yield quietly
#   try { ... } finally { Exit-ThemeFlowLock -Lock $lock }

$script:ThemeFlowLockStream = $null

function Enter-ThemeFlowLock {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Name,
        [int]$WaitSeconds = 0
    )

    $runtimeDir = Join-Path $Root "data\runtime"
    New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
    $lockPath = Join-Path $runtimeDir "$Name.lock"

    $deadline = (Get-Date).AddSeconds([Math]::Max(0, $WaitSeconds))
    while ($true) {
        try {
            # FileMode.OpenOrCreate + FileShare.None => at most one handle.
            $stream = [System.IO.File]::Open(
                $lockPath,
                [System.IO.FileMode]::OpenOrCreate,
                [System.IO.FileAccess]::ReadWrite,
                [System.IO.FileShare]::None
            )
            # UTF8Encoding($false) => no BOM in the lock file.
            $payload = "pid=$PID started_at=$([DateTimeOffset]::Now.ToString('o')) host=$($env:COMPUTERNAME)"
            $info = (New-Object System.Text.UTF8Encoding($false)).GetBytes($payload)
            $stream.SetLength(0)
            $stream.Write($info, 0, $info.Length)
            $stream.Flush()
            $script:ThemeFlowLockStream = $stream
            return [PSCustomObject]@{
                Path   = $lockPath
                Stream = $stream
                Name   = $Name
                Pid    = $PID
            }
        } catch [System.IO.IOException] {
            # Handle held => another instance is running.
            if ((Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 500
                continue
            }
            $holder = "(peer holds the handle; content not readable)"
            try {
                $fs = [System.IO.File]::Open(
                    $lockPath,
                    [System.IO.FileMode]::Open,
                    [System.IO.FileAccess]::Read,
                    [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
                )
                try {
                    $reader = New-Object System.IO.StreamReader($fs)
                    $holder = $reader.ReadToEnd().Trim()
                } finally { $fs.Dispose() }
            } catch { }
            Write-Warning ("[{0}] another instance is running; skipping this slot. lock={1} holder={2}" -f $Name, $lockPath, $holder)
            return $null
        } catch [System.UnauthorizedAccessException] {
            Write-Warning ("[{0}] cannot create lock file (permissions); continuing with concurrency risk: {1}" -f $Name, $lockPath)
            return [PSCustomObject]@{ Path = $null; Stream = $null; Name = $Name; Pid = $PID }
        }
    }
}

function Exit-ThemeFlowLock {
    param([Parameter(Mandatory = $false)]$Lock)

    if ($null -eq $Lock) { return }
    $stream = $Lock.Stream
    if ($null -eq $stream) {
        $stream = $script:ThemeFlowLockStream
    }
    if ($null -ne $stream) {
        try { $stream.Dispose() } catch { }
    }
    $script:ThemeFlowLockStream = $null
}

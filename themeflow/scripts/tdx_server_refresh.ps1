$ErrorActionPreference = "Stop"

$Root = "C:\share\trade\themeflow"
$RuntimePython = Join-Path $Root ".venv-runtime\Scripts\python.exe"
$Python = if (Test-Path $RuntimePython) { $RuntimePython } else { "D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe" }

$RefreshExit = 0
Push-Location $Root
try {
  & $Python -m themeflow.cli tdx-server-refresh --mode auto
  $RefreshExit = $LASTEXITCODE
}
finally {
  Pop-Location
}

# --- TDX pool health alert (added 2026-11-07) --------------------------------
# Why this exists:
#   The TDX server pool dropped to healthy_count = 0 on 2026-10-22 and stayed dead
#   for 15 days without anyone noticing, because this task always exited 0 even
#   when 149/149 candidates failed. Downstream symptoms: the daily bars under
#   F:\share\trade_data\market\d were frozen at 2026-10-22, ThemeFlow intraday
#   quotes were all "available: false", ReviewAnalysis failed every afternoon.
#
# What this block does when healthy_count == 0:
#   1) appends one marker line to data\runtime\tdx_health_alerts.jsonl
#   2) sends one Telegram message (credentials from configs\telegram_fetch.local.ini)
#   3) exits with code 2 so Task Scheduler shows this task as FAILED
#
# NOTE: keep this file ASCII-only. Task Scheduler runs it with powershell.exe
# (Windows PowerShell 5.1), which decodes a BOM-less UTF-8 file as the system ANSI
# code page. Any non-ASCII character breaks the whole script at parse time -- that
# is exactly how ThemeFlow-PreMarket / -Intraday failed on 2026-10-23.

$AlertExit = $RefreshExit
$HealthPath = Join-Path $Root "data\runtime\tdx_server_health.jsonl"

if (Test-Path -LiteralPath $HealthPath) {
  try {
    $LastLine = Get-Content -LiteralPath $HealthPath -Tail 1 -ErrorAction Stop
    $Health = $LastLine | ConvertFrom-Json
    $HealthyCount = [int]$Health.healthy_count

    if ($HealthyCount -eq 0) {
      $Candidate = $Health.candidate_count
      $ErrJson = $Health.errors | ConvertTo-Json -Compress
      $Message = "[ThemeFlow] TDX quote source DOWN: healthy_count=0 of $Candidate candidates. errors=$ErrJson. Daily bars will NOT update and intraday quotes are unusable."

      # 1) local marker (BOM-less UTF-8, consistent with the other jsonl ledgers)
      $AlertLog = Join-Path $Root "data\runtime\tdx_health_alerts.jsonl"
      $Record = [ordered]@{
        detected_at     = (Get-Date).ToString("o")
        generated_at    = $Health.generated_at
        healthy_count   = $HealthyCount
        candidate_count = $Candidate
        errors          = $Health.errors
      }
      $Json = $Record | ConvertTo-Json -Compress
      $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
      [System.IO.File]::AppendAllText($AlertLog, ($Json + "`r`n"), $Utf8NoBom)
      Write-Warning $Message

      # 2) Telegram notification
      $IniPath = Join-Path $Root "configs\telegram_fetch.local.ini"
      if (Test-Path -LiteralPath $IniPath) {
        $BotToken = $null
        $ChatId = $null
        foreach ($Line in (Get-Content -LiteralPath $IniPath -ErrorAction SilentlyContinue)) {
          if ($Line -match '^\s*bot_token\s*=\s*(\S+)') {
            $BotToken = $Matches[1]
          }
          elseif ($Line -match '^\s*chat_id\s*=\s*(\S+)') {
            $ChatId = $Matches[1]
          }
        }
        if ($BotToken -and $ChatId) {
          try {
            $Body = @{ chat_id = $ChatId; text = $Message }
            $Uri = "https://api.telegram.org/bot{0}/sendMessage" -f $BotToken
            Invoke-RestMethod -Uri $Uri -Method Post -Body $Body -TimeoutSec 10 -ErrorAction Stop | Out-Null
            Write-Warning "Telegram alert sent."
          }
          catch {
            Write-Warning ("Telegram alert failed: " + $_.Exception.Message)
          }
        }
        else {
          Write-Warning "Telegram credentials not found; alert not sent."
        }
      }
      else {
        Write-Warning "telegram_fetch.local.ini not found; alert not sent."
      }

      # 3) make the failure visible in Task Scheduler
      if ($AlertExit -eq 0) {
        $AlertExit = 2
      }
    }
  }
  catch {
    Write-Warning ("TDX health check failed: " + $_.Exception.Message)
  }
}

exit $AlertExit

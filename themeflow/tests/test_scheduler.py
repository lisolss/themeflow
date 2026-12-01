import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from themeflow.scheduler.windows_tasks import load_scheduler_config, scheduled_task_specs


class SchedulerTests(unittest.TestCase):
    def test_default_scheduler_config_covers_pre_intraday_and_post_market(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            config = load_scheduler_config(root)
            specs = scheduled_task_specs(root, config)

            by_name = {item["name"]: item for item in specs}
            self.assertEqual({"ThemeFlow-PreMarket", "ThemeFlow-Intraday", "ThemeFlow-PostMarket", "ThemeFlow-LLMPreReview", "ThemeFlow-SecondWaveRefresh", "ThemeFlow-TdxServerRefresh", "ThemeFlow-TelegramFetch"}, set(by_name))
            self.assertEqual(str(root / "scripts" / "pre_market.ps1"), by_name["ThemeFlow-PreMarket"]["script"])
            self.assertEqual(str(root / "scripts" / "intraday.ps1"), by_name["ThemeFlow-Intraday"]["script"])
            self.assertEqual(str(root / "scripts" / "post_market.ps1"), by_name["ThemeFlow-PostMarket"]["script"])
            self.assertEqual(str(root / "scripts" / "llm_pre_review.ps1"), by_name["ThemeFlow-LLMPreReview"]["script"])
            self.assertEqual(["08:50"], by_name["ThemeFlow-PreMarket"]["times"])
            self.assertGreaterEqual(len(by_name["ThemeFlow-Intraday"]["times"]), 3)
            self.assertIn("15:40", by_name["ThemeFlow-PostMarket"]["times"])
            self.assertEqual(["09:05", "15:55"], by_name["ThemeFlow-LLMPreReview"]["times"])
            self.assertEqual(str(root / "scripts" / "tdx_server_refresh.ps1"), by_name["ThemeFlow-TdxServerRefresh"]["script"])
            self.assertEqual(["08:20", "09:20", "10:20", "11:20", "12:20", "13:20", "14:20", "15:20"], by_name["ThemeFlow-TdxServerRefresh"]["times"])
            self.assertEqual(30, by_name["ThemeFlow-TelegramFetch"]["interval_minutes"])
            self.assertEqual(str(root / "scripts" / "telegram_fetch.ps1"), by_name["ThemeFlow-TelegramFetch"]["script"])

    def test_powershell_telegram_schedule_expands_to_every_thirty_minutes(self):
        root = Path(__file__).resolve().parents[1]
        common = root / "scripts" / "scheduler_common.ps1"
        command = f"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
. "{common}"
$payload = Read-ThemeFlowSchedulerConfig -Root "{root}"
$spec = Get-ThemeFlowTaskSpecs $payload | Where-Object {{ $_.Key -eq "telegram_fetch" }}
[pscustomobject]@{{ Times = @($spec.Times); Interval = [int]$spec.Task.interval_minutes }} | ConvertTo-Json -Compress
"""
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(30, payload["Interval"])
        self.assertEqual(48, len(payload["Times"]))
        self.assertEqual("00:00", payload["Times"][0])
        self.assertEqual("23:30", payload["Times"][-1])

    def test_second_wave_refresh_runs_from_0830_to_1600_every_five_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs = scheduled_task_specs(root, load_scheduler_config(root))
            by_key = {item["key"]: item for item in specs}

            refresh = by_key["second_wave_refresh"]
            self.assertEqual("ThemeFlow-SecondWaveRefresh", refresh["name"])
            self.assertEqual(["08:30"], refresh["times"])
            self.assertEqual("08:30", refresh["start_time"])
            self.assertEqual("16:00", refresh["end_time"])
            self.assertEqual(5, refresh["interval_minutes"])
            self.assertEqual(str(root / "scripts" / "second_wave_refresh.ps1"), refresh["script"])
    def test_scheduler_config_file_overrides_defaults_without_dropping_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "scheduler.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "tasks": {
                        "pre_market": {"enabled": True, "times": ["08:40"]},
                        "intraday": {"enabled": False, "times": ["10:15"]},
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            config = load_scheduler_config(root)
            specs = scheduled_task_specs(root, config)

            by_name = {item["name"]: item for item in specs}
            self.assertEqual(["08:40"], by_name["ThemeFlow-PreMarket"]["times"])
            self.assertFalse(by_name["ThemeFlow-Intraday"]["enabled"])
            self.assertEqual(["10:15"], by_name["ThemeFlow-Intraday"]["times"])
            self.assertIn("ThemeFlow-PostMarket", by_name)
            self.assertIn("ThemeFlow-LLMPreReview", by_name)


    def test_powershell_task_specification_has_unique_task_names(self):
        root = Path(__file__).resolve().parents[1]
        common = root / "scripts" / "scheduler_common.ps1"
        command = f"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
. "{common}"
$payload = Read-ThemeFlowSchedulerConfig -Root "{root}"
Get-ThemeFlowTaskSpecs $payload | Select-Object Key,Name | ConvertTo-Json -Compress
"""
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

        self.assertEqual(0, completed.returncode, completed.stderr)
        rows = json.loads(completed.stdout)
        names = [row["Name"] for row in rows]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("ThemeFlow-TdxServerRefresh", names)

    def test_powershell_status_reports_every_configured_task_and_query_identity(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts" / "scheduler_status.ps1"
        command = f"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
function Get-ScheduledTask {{
  [CmdletBinding()]
  param([string]$TaskName)
  [pscustomobject]@{{ State = "Ready" }}
}}
function Get-ScheduledTaskInfo {{
  [CmdletBinding()]
  param([string]$TaskName)
  [pscustomobject]@{{
    LastRunTime = [datetime]"2026-07-10T08:00:00"
    NextRunTime = [datetime]"2026-07-13T08:00:00"
    LastTaskResult = 0
  }}
}}
& "{script}" -Root "{root}"
"""
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertIsInstance(payload, list)
        self.assertTrue(all(row.get("queried_by") for row in payload))
        rows = payload
        self.assertEqual(
            {"ThemeFlow-PreMarket", "ThemeFlow-Intraday", "ThemeFlow-PostMarket", "ThemeFlow-LLMPreReview", "ThemeFlow-SecondWaveRefresh", "ThemeFlow-TdxServerRefresh", "ThemeFlow-TelegramFetch"},
            {row["name"] for row in rows},
        )

    def test_powershell_status_classifies_not_found_as_missing(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts" / "scheduler_status.ps1"
        command = f"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
function Get-ScheduledTask {{
  [CmdletBinding()]
  param([string]$TaskName)
  if ($TaskName -eq "ThemeFlow-LLMPreReview") {{
    Write-Error "missing" -Category ObjectNotFound -ErrorId "TaskNotFound" -TargetObject $TaskName -ErrorAction Stop
  }}
  [pscustomobject]@{{ State = "Ready" }}
}}
function Get-ScheduledTaskInfo {{
  [CmdletBinding()]
  param([string]$TaskName)
  [pscustomobject]@{{ LastRunTime = [datetime]::MinValue; NextRunTime = [datetime]::MinValue; LastTaskResult = 0 }}
}}
& "{script}" -Root "{root}"
"""
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        payload = json.loads(completed.stdout)
        rows = {row["name"]: row for row in payload}
        self.assertFalse(rows["ThemeFlow-LLMPreReview"]["installed"])
        self.assertNotIn("error", rows["ThemeFlow-LLMPreReview"])

    def test_standalone_telegram_scheduler_installer_does_not_reinstall_core_tasks(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts" / "install_telegram_scheduler.ps1"
        self.assertTrue(script.exists())
        text = script.read_text(encoding="utf-8")
        self.assertIn("ThemeFlow-TelegramFetch", text)
        self.assertIn("telegram_fetch", text)
        self.assertIn("Register-ScheduledTask", text)
        self.assertNotIn("install_scheduler.ps1", text)
        self.assertNotIn("pre_market", text)
        self.assertNotIn("second_wave_refresh", text)

    def test_scheduler_install_restarts_long_running_second_wave_task_after_crash(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / "scripts" / "install_scheduler.ps1").read_text(encoding="utf-8")
        self.assertIn("RestartCount", text)
        self.assertIn("RestartInterval", text)
        self.assertIn('second_wave_refresh', text)

    def test_scheduler_lifecycle_scripts_share_one_task_specification(self):
        root = Path(__file__).resolve().parents[1]
        common = root / "scripts" / "scheduler_common.ps1"
        self.assertTrue(common.exists(), str(common))
        common_text = common.read_text(encoding="utf-8")
        self.assertIn("Get-ThemeFlowTaskSpecs", common_text)
        self.assertIn("LLMPreReview", common_text)
        for name in ("install_scheduler.ps1", "scheduler_status.ps1", "uninstall_scheduler.ps1"):
            text = (root / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn("scheduler_common.ps1", text, name)
            self.assertIn("Get-ThemeFlowTaskSpecs", text, name)


if __name__ == "__main__":
    unittest.main()



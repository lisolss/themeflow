import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.cli import main
from themeflow.system.doctor import run_doctor


def _write_bar_dates(path: Path, dates_and_closes: list[tuple[str, float]]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for day, close in dates_and_closes:
        rows.append(f"{day} 15:00,{close},{close},{close},{close},100,1000")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class DoctorScriptsTests(unittest.TestCase):
    def test_doctor_reports_required_paths_and_optional_adapters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            info = root / "info"
            (market / "d").mkdir(parents=True)
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\n", encoding="utf-8")
            (market / "stock_list_tdx.cvs").write_text(
                "code,sse,code,volunit,decimal_point,name,pre_close,sse,value\n"
                "000001,sz,000001,100,2,平安银行,1,sz,\n"
                "510300,sh,510300,100,3,沪深300ETF,4,sh,\n",
                encoding="utf-8",
            )
            _write_bar_dates(market / "d" / "000001.csv", [
                ("2026-06-12", 100),
                ("2026-06-15", 101),
            ])
            (info / "signals").mkdir(parents=True)
            config = root / "themeflow.json"
            config.write_text(json.dumps({"project_root": str(root), "market_root": str(market), "info_root": str(info), "reports_root": str(root / "reports"), "event_memory": {"retention_trading_days": 10}, "live_news": {"fast_fetch_enabled": False}}), encoding="utf-8")
            (root / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "tasks": {"resurrection_review": "codex-5.5", "state_explain": "claude-opus-4-7-max-ops"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "codex-5.5",
                            },
                            "claude-opus-4-7-max-ops": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CLAUDE_BASE",
                                "api_key_env": "MISSING_CLAUDE_KEY",
                                "model_id": "claude-opus-4-7",
                                "extra": {"ops_mode": "max"},
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            with patch.dict("os.environ", {"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}, clear=False):
                report = run_doctor(config)

            self.assertTrue(report["ok"])
            self.assertTrue(report["checks"]["market_daily"]["ok"])
            self.assertEqual(report["universe"]["total_assets"], 2)
            self.assertEqual(report["universe"]["asset_types"]["stock"], 1)
            self.assertEqual(report["universe"]["asset_types"]["etf"], 1)
            self.assertIn("tdx_live", report["optional_adapters"])
            self.assertEqual(10, report["event_memory"]["retention_trading_days"])
            self.assertEqual("not_initialized", report["event_memory"]["status"])
            self.assertEqual("disabled", report["live_news"]["status"])
            llm = report["optional_adapters"]["llm"]
            self.assertEqual("partial", llm["status"])
            providers = {item["name"]: item for item in llm["providers"]}
            self.assertEqual("configured", providers["codex-5.5"]["status"])
            self.assertEqual("dry_run", providers["claude-opus-4-7-max-ops"]["status"])
            self.assertEqual("codex-5.5", llm["task_routes"]["resurrection_review"])

    def test_cli_doctor_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "themeflow.json"
            output = root / "doctor.json"
            config.write_text(json.dumps({"market_root": str(root / "missing_market"), "info_root": str(root / "missing_info"), "reports_root": str(root / "reports")}), encoding="utf-8")

            code = main(["doctor", "--config", str(config), "--output", str(output)])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertFalse(payload["ok"])
            self.assertFalse(payload["checks"]["market_daily"]["ok"])

    def test_windows_schedule_scripts_exist_and_call_themeflow_cli(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("pre_market.ps1", "intraday.ps1", "post_market.ps1"):
            script = root / "scripts" / name
            self.assertTrue(script.exists(), name)
            text = script.read_text(encoding="utf-8")
            self.assertIn("-m themeflow.cli", text)
            self.assertIn("D:\\Hermes\\python\\cpython-3.11.15-windows-x86_64-none\\python.exe", text)
            self.assertIn("--config", text)
            self.assertNotIn('--benchmark-code "000001"', text)
            if name in {"pre_market.ps1", "intraday.ps1"}:
                self.assertIn("all_summary.json", text)
                self.assertIn("all_summary_deduped.json", text)
            if name == "intraday.ps1":
                self.assertIn("capital-snapshot", text)
                self.assertIn("--intraday-quotes-json", text)
                self.assertIn("--state-root", text)
                self.assertRegex(text, r"--batch-size\s+80\s+`")
                self.assertRegex(text, r"--quote-provider\s+pytdx\s+`")
                self.assertRegex(text, r"--max-workers\s+8\s+`")

    def test_tdx_server_refresh_script_uses_project_runtime_and_auto_mode(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts" / "tdx_server_refresh.ps1"

        self.assertTrue(script.exists(), str(script))
        text = script.read_text(encoding="utf-8")
        self.assertIn(".venv-runtime\\Scripts\\python.exe", text)
        self.assertIn("tdx-server-refresh", text)
        self.assertIn("--mode auto", text)
        self.assertIn("Push-Location", text)
        self.assertIn("Pop-Location", text)

    def test_second_wave_refresh_script_runs_five_minute_window_and_supports_once(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts" / "second_wave_refresh.ps1"
        self.assertTrue(script.exists(), str(script))
        text = script.read_text(encoding="utf-8")
        self.assertIn("second-wave-refresh", text)
        self.assertIn("08:30", text)
        self.assertIn("16:00", text)
        self.assertIn("IntervalMinutes", text)
        self.assertIn("[switch]$Once", text)
        self.assertIn("Start-Sleep", text)
        self.assertIn("Start-Sleep -Seconds ([math]::Max", text)
        self.assertIn("[double]$elapsedMinutes", text)
        self.assertNotIn("$elapsedMinutes = [math]::Max", text)
    def test_runtime_scripts_prefer_project_venv_before_hermes_python(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("pre_market.ps1", "intraday.ps1", "post_market.ps1", "gui.ps1", "tdx_server_refresh.ps1"):
            text = (root / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn(".venv-runtime\\Scripts\\python.exe", text, name)
            self.assertIn("Test-Path $RuntimePython", text, name)
            self.assertIn("D:\\Hermes\\python\\cpython-3.11.15-windows-x86_64-none\\python.exe", text, name)


if __name__ == "__main__":
    unittest.main()



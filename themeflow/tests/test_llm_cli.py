import json
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.cli import main
from themeflow.llm.config_loader import load_llm_router, summarize_llm_config
from themeflow.llm.providers.openai_compatible import OpenAICompatibleProvider
from themeflow.llm.router import LLMRouter


class LLMCliTests(unittest.TestCase):
    def test_router_uses_task_model_mapping(self):
        router = LLMRouter({"message_extract": "dry"}, {"dry": lambda prompt: {"ok": prompt}})
        self.assertEqual(router.call("message_extract", "hello"), {"ok": "hello"})

    def test_openai_provider_dry_run_does_not_call_network(self):
        provider = OpenAICompatibleProvider(base_url="https://example.invalid/v1", api_key="x", model_id="codex-5.5", dry_run=True)
        result = provider.chat("system", "user")
        self.assertEqual(result["model"], "codex-5.5")
        self.assertTrue(result["dry_run"])

    def test_load_llm_router_from_config_uses_dry_run_when_env_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "llm_routes.json"
            config.write_text(
                json.dumps(
                    {
                        "tasks": {"message_extract": "codex-5.5", "state_explain": "claude-opus-4-7-max-ops"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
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

            router = load_llm_router(config)
            codex = router.call("message_extract", "ping")
            claude = router.call("state_explain", "ping")

            self.assertTrue(codex["dry_run"])
            self.assertEqual(codex["model"], "codex-5.5")
            self.assertTrue(claude["dry_run"])
            self.assertEqual(claude["extra"]["ops_mode"], "max")

    def test_cli_llm_check_uses_configured_task_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "llm_routes.json"
            output = Path(tmp) / "llm_check.json"
            config.write_text(
                json.dumps(
                    {
                        "tasks": {"resurrection_review": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
                                "model_id": "codex-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            code = main(["llm-check", "--routes-config", str(config), "--task", "resurrection_review", "--output", str(output)])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["task"], "resurrection_review")
            self.assertEqual(payload["response"]["model"], "codex-5.5")
            self.assertTrue(payload["response"]["dry_run"])

    def test_summarize_llm_config_reports_provider_status_and_task_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "llm_routes.json"
            config.write_text(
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

            status = summarize_llm_config(config, env={"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"})

            self.assertTrue(status["exists"])
            providers = {item["name"]: item for item in status["providers"]}
            self.assertEqual("configured", providers["codex-5.5"]["status"])
            self.assertEqual("dry_run", providers["claude-opus-4-7-max-ops"]["status"])
            self.assertEqual(["resurrection_review"], providers["codex-5.5"]["tasks"])
            self.assertEqual("max", providers["claude-opus-4-7-max-ops"]["extra"]["ops_mode"])
            self.assertEqual("codex-5.5", status["task_routes"]["resurrection_review"])
            self.assertFalse(status["llm_can_trigger_state"])

    def test_summarize_llm_config_uses_local_secrets_file_without_exposing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "llm_routes.json"
            config.write_text(
                json.dumps(
                    {
                        "tasks": {"state_explain": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret-key"}),
                encoding="utf-8",
            )

            status = summarize_llm_config(config, env={})

            provider = status["providers"][0]
            self.assertEqual("configured", provider["status"])
            self.assertTrue(status["secrets_exists"])
            self.assertEqual(str(root / "llm_secrets.local.json"), status["secrets_path"])
            self.assertEqual("local_secret", provider["base_url_source"])
            self.assertEqual("local_secret", provider["api_key_source"])
            self.assertNotIn("secret-key", json.dumps(status))

    def test_summarize_llm_config_exposes_human_pre_review_feature_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "llm_routes.json"
            config.write_text(
                json.dumps(
                    {
                        "features": {
                            "human_pre_review_enabled": True,
                            "external_news_agent_enabled": False,
                        },
                        "tasks": {
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "deepseek-r1",
                            "human_pre_review_synthesis": "codex-5.5",
                            "human_pre_review_news": "glm-4",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
                                "model_id": "gpt-5.5",
                            },
                            "deepseek-r1": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_DEEPSEEK_BASE",
                                "api_key_env": "MISSING_DEEPSEEK_KEY",
                                "model_id": "deepseek-reasoner",
                            },
                            "glm-4": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_GLM_BASE",
                                "api_key_env": "MISSING_GLM_KEY",
                                "model_id": "glm-4-plus",
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            status = summarize_llm_config(config, env={})

            self.assertEqual(True, status["features"]["human_pre_review_enabled"])
            self.assertEqual(False, status["features"]["external_news_agent_enabled"])
            self.assertEqual("deepseek-r1", status["task_routes"]["human_pre_review_bear"])
            providers = {item["name"]: item for item in status["providers"]}
            self.assertEqual(["human_pre_review_news"], providers["glm-4"]["tasks"])

    def test_cli_llm_pre_review_dry_run_does_not_write_fake_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": True},
                        "tasks": {
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                            "human_pre_review_news": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_mlcc", "theme_name": "MLCC", "priority": "P1"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            output = root / "reports" / "gui" / "llm_pre_review_latest.json"

            code = main([
                "llm-pre-review",
                "--project-root",
                str(root),
                "--config",
                str(config_path),
                "--limit",
                "3",
                "--source",
                "unit",
                "--output",
                str(output),
            ])

            self.assertEqual(0, code)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual("provider_not_configured", payload["status"])
            self.assertEqual(0, payload["created_count"])
            self.assertFalse((reports / "daily" / "llm_reviews.jsonl").exists())

    def test_cli_llm_pre_review_emits_progress_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": False},
                        "tasks": {
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_gold", "theme_name": "黄金", "priority": "P1", "ranking_score": 0.91}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                def call(self, task, prompt):
                    payloads = {
                        "human_pre_review_bull": {"arguments": ["资金回流"]},
                        "human_pre_review_bear": {"arguments": ["外部新闻缺失"]},
                        "human_pre_review_synthesis": {"conclusion": "建议观察", "confidence": "中", "data_gaps": [], "human_checklist": []},
                    }
                    return {"choices": [{"message": {"content": json.dumps(payloads[task], ensure_ascii=False)}}]}

            output = root / "reports" / "gui" / "llm_pre_review_latest.json"
            stream = io.StringIO()
            with patch("themeflow.gui.service.load_llm_router", return_value=FakeRouter()), patch("sys.stdout", stream):
                code = main([
                    "llm-pre-review",
                    "--project-root",
                    str(root),
                    "--config",
                    str(config_path),
                    "--limit",
                    "1",
                    "--source",
                    "gui",
                    "--no-external-news",
                    "--output",
                    str(output),
                ])

            self.assertEqual(0, code)
            lines = stream.getvalue().splitlines()
            progress = [json.loads(line.removeprefix("THEMEFLOW_PROGRESS ")) for line in lines if line.startswith("THEMEFLOW_PROGRESS ")]
            self.assertGreaterEqual(len(progress), 3)
            self.assertEqual("discover", progress[0]["stage"])
            self.assertEqual("done", progress[-1]["stage"])
            self.assertTrue(output.exists())


if __name__ == "__main__":
    unittest.main()

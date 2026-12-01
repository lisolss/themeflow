from pathlib import Path
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from themeflow.cli import main

# 量化系统统一使用的模型（本机 magpie 路由 http://127.0.0.1:3425/v1）。
# 变更历史：deepseek-flash -> deepseek-v4.1-flash-ds(2026-10-22)
#           -> deepseek-v4.1-flash(2026-10-27，因 magpie 关闭了 -ds 对应的 j1 profile，调用 404)。
# 改模型时这里必须同步更新，否则说明 shipped 配置与本测试的期望脱节。
EXPECTED_MODEL = "deepseek-v4.1-flash"


class IndustryLLMRouteTests(unittest.TestCase):
    def test_industry_playbook_route_isolated_and_uses_expected_model(self):
        path = Path(__file__).parents[1] / "configs" / "industry_playbook_llm_routes.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(config["tasks"]["playbook_generation"], "deepseek")
        provider = config["providers"]["deepseek"]
        self.assertEqual(provider["model_id"], EXPECTED_MODEL)
        self.assertNotEqual(path.name, "llm_routes.json")

    def test_all_themeflow_tasks_share_one_provider_and_model(self):
        """Every shipped route must resolve to the same live deepseek provider/model.

        Both config files deliberately share one provider name so that either can be
        loaded for any task without a KeyError (see llm/config_loader.load_llm_router,
        which raises on an unregistered provider rather than falling back).
        """
        configs = Path(__file__).parents[1] / "configs"
        seen_tasks: set[str] = set()
        for name in ("llm_routes.json", "industry_playbook_llm_routes.json"):
            config = json.loads((configs / name).read_text(encoding="utf-8"))
            providers = config["providers"]
            self.assertTrue(providers, f"{name} declares no providers")
            for provider_name, spec in providers.items():
                self.assertEqual(
                    spec["model_id"], EXPECTED_MODEL,
                    f"{name}: provider {provider_name} model_id={spec['model_id']}",
                )
            for task, provider_name in config["tasks"].items():
                self.assertIn(
                    provider_name, providers,
                    f"{name}: task {task} routes to unregistered provider {provider_name!r}",
                )
                seen_tasks.add(task)
        self.assertEqual(len(seen_tasks), 16)

    def test_generate_defaults_to_isolated_industry_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            main(["industry-watch", "add", "创新药", "--project-root", tmp])
            captured = {}

            class Router:
                def call(self, task, prompt):
                    captured["task"] = task
                    return {"dry_run": True, "model": "gpt-5.6-sol"}

            output = io.StringIO()
            with patch("themeflow.cli.load_llm_router", side_effect=lambda path: captured.update({"path": Path(path)}) or Router()), contextlib.redirect_stdout(output):
                code = main(["industry-watch", "generate", "创新药", "--project-root", tmp])
            self.assertEqual(code, 0)
            self.assertEqual(captured["task"], "playbook_generation")
            self.assertEqual(captured["path"], Path(tmp) / "configs" / "industry_playbook_llm_routes.json")


if __name__ == "__main__":
    unittest.main()

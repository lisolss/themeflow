from __future__ import annotations

import argparse
import json
from pathlib import Path

from themeflow.llm.config_loader import load_llm_router
from themeflow.opportunity.telegram_tracker import LLMObservationAnalyzer, TelegramIndustryTracker


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="telegram_watch_cli")
    parser.add_argument("--project-root", default="C:/share/trade/themeflow")
    parser.add_argument("--routes-config", default=None)
    parser.add_argument("--as-of", default=None)
    parser.add_argument(
        "--max-messages-per-run",
        type=int,
        default=3,
        help="每个行业本轮最多调用LLM分析的匹配消息数；积压消息留到下一轮",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.project_root)
    routes = Path(args.routes_config) if args.routes_config else root / "configs" / "llm_routes.json"
    router = load_llm_router(routes) if routes.exists() else None
    result = TelegramIndustryTracker(
        root,
        analyzer=LLMObservationAnalyzer(router),
        max_messages_per_run=args.max_messages_per_run,
    ).run_once(as_of=args.as_of or None)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if not result.get("errors") else 1


if __name__ == "__main__":
    raise SystemExit(main())
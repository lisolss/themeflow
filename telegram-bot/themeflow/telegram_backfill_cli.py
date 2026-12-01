from __future__ import annotations

import argparse
import json
from pathlib import Path

from themeflow.llm.config_loader import load_llm_router
from themeflow.opportunity.telegram_backfill import TelegramHistoryBackfill
from themeflow.opportunity.telegram_tracker import LLMObservationAnalyzer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="telegram_backfill_cli")
    parser.add_argument("--project-root", default="C:/share/trade/themeflow")
    parser.add_argument("--routes-config", default=None)
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--industry-id", default=None)
    parser.add_argument(
        "--max-items-per-run",
        type=int,
        default=5,
        help="本轮最多回补的历史 unavailable/dry_run 观察；默认 5 条。",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="一次性回补全部剩余历史 unavailable/dry_run 观察。",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.project_root)
    routes = Path(args.routes_config) if args.routes_config else root / "configs" / "llm_routes.json"
    router = load_llm_router(routes) if routes.exists() else None
    result = TelegramHistoryBackfill(
        root,
        analyzer=LLMObservationAnalyzer(router),
        max_items_per_run=None if args.all else args.max_items_per_run,
    ).run_once(
        as_of=args.as_of or None,
        industry_id=args.industry_id or None,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if not result.get("errors") else 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import json
from pathlib import Path

from themeflow.cycle.engine import CycleCoordinator
from themeflow.cycle.maintenance import run_initial_maintenance


def main() -> int:
    parser = argparse.ArgumentParser(description="ThemeFlow Cycle V2 unified CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-maintenance", help="Archive noisy legacy backlog and fast-forward TG watermarks")
    p_init.add_argument("--project-root", default=".")
    p_init.add_argument("--as-of-date", default=None)

    p_sync = sub.add_parser("sync-bars", help="Sync missing 688* STAR Market daily bars into private cache")
    p_sync.add_argument("--project-root", default=".")
    p_sync.add_argument("--config", default=None)
    p_sync.add_argument("--as-of-date", default=None)
    p_sync.add_argument("--offline", action="store_true")

    p_pur = sub.add_parser("sync-purity", help="Sync official CSI thematic index weights & Eastmoney ZYGC main-business cache")
    p_pur.add_argument("--project-root", default=".")
    p_pur.add_argument("--config", default=None)
    p_pur.add_argument("--csi-only", action="store_true")
    p_pur.add_argument("--priority-only", action="store_true")
    p_pur.add_argument("--max-age-days", type=int, default=45)
    p_pur.add_argument("--max-fetch", type=int, default=None)

    p_pos = sub.add_parser("sync-positioning", help="Sync PIT quarterly mutual fund holdings cache for institutional positioning")
    p_pos.add_argument("--project-root", default=".")
    p_pos.add_argument("--config", default=None)
    p_pos.add_argument("--quarters", type=int, default=12)
    p_pos.add_argument("--force", action="store_true")

    p_hf = sub.add_parser("sync-hf", help="Sync configured high-frequency futures & macro indicators")
    p_hf.add_argument("--project-root", default=".")
    p_hf.add_argument("--config", default=None)

    p_run = sub.add_parser("run-daily", help="Run Cycle V2 L1 radar + L2 watched cycle update")
    p_run.add_argument("--project-root", default=".")
    p_run.add_argument("--config", default=None)
    p_run.add_argument("--as-of-date", default=None)
    p_run.add_argument("--phase", default="post_market")
    p_run.add_argument("--sync-bars", action="store_true")
    p_run.add_argument("--with-weekly-delta", action="store_true")
    p_run.add_argument("--with-weekly-delta-auto", action="store_true")
    p_run.add_argument("--no-llm", action="store_true")
    p_run.add_argument("--reseed", action="store_true")

    p_bt = sub.add_parser("backtest-pit", help="Run PIT historical forward-return validation")
    p_bt.add_argument("--project-root", default=".")
    p_bt.add_argument("--config", default=None)
    p_bt.add_argument("--start-date", default="2019-07-01")
    p_bt.add_argument("--end-date", default=None)

    args = parser.parse_args()
    root = Path(args.project_root).resolve()

    if args.command == "init-maintenance":
        res = run_initial_maintenance(project_root=root, as_of_date=args.as_of_date)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    coord = CycleCoordinator(root, config_path=getattr(args, "config", None))
    if args.command == "sync-bars":
        res = coord.sync_bars(target_date=args.as_of_date, allow_network=not args.offline)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "sync-purity":
        res = coord.sync_purity(
            csi_only=args.csi_only,
            priority_only=args.priority_only,
            max_age_days=args.max_age_days,
            max_fetch=args.max_fetch,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "sync-positioning":
        res = coord.sync_positioning(quarters=args.quarters, force=args.force)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "sync-hf":
        res = coord.sync_hf()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "run-daily":
        res = coord.run_daily(
            as_of_date=args.as_of_date,
            phase=args.phase,
            with_weekly_delta=args.with_weekly_delta,
            with_weekly_delta_auto=args.with_weekly_delta_auto,
            use_llm=not args.no_llm,
            sync_missing_bars=args.sync_bars,
            force_reseed=args.reseed,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "backtest-pit":
        res = coord.run_backtest_pit(start_date=args.start_date, end_date=args.end_date)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

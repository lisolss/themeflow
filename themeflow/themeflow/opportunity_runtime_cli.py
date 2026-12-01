from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json
from themeflow.opportunity.runtime import OpportunityRuntime


def _config_market_root(config_path: str | None) -> Path | None:
    if not config_path:
        return None
    path = Path(config_path)
    if not path.exists():
        return None
    try:
        payload: Any = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    raw = payload.get("market_root") if isinstance(payload, dict) else None
    return Path(str(raw)) if raw else None


def _isolated_project_root(project_root: Path) -> tuple[tempfile.TemporaryDirectory[str], Path]:
    holder = tempfile.TemporaryDirectory(prefix="themeflow-opportunity-dry-run-")
    isolated = Path(holder.name)
    source_opportunity = project_root / "data" / "opportunity"
    target_opportunity = isolated / "data" / "opportunity"
    target_opportunity.mkdir(parents=True, exist_ok=True)
    for name in ("watch_registry.json", "source_watermarks.json", "pending_verifications.json", "pending_verifications.jsonl"):
        source = source_opportunity / name
        if source.exists():
            shutil.copy2(source, target_opportunity / name)
    source_playbooks = source_opportunity / "playbooks"
    if source_playbooks.exists():
        shutil.copytree(source_playbooks, target_opportunity / "playbooks")
    source_event_memory = project_root / "data" / "event_memory"
    target_event_memory = isolated / "data" / "event_memory"
    if source_event_memory.exists():
        target_event_memory.mkdir(parents=True, exist_ok=True)
        for name in ("events.json",):
            source = source_event_memory / name
            if source.exists():
                shutil.copy2(source, target_event_memory / name)
    source_indicator = source_opportunity / "indicator_observations.jsonl"
    if source_indicator.exists():
        shutil.copy2(source_indicator, target_opportunity / source_indicator.name)
    return holder, isolated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="themeflow-opportunity-runtime")
    parser.add_argument("--project-root", default="C:/share/trade/themeflow")
    parser.add_argument("--phase", choices=sorted(OpportunityRuntime.PHASES), required=True)
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--market-root", default=None)
    parser.add_argument("--intraday-quotes", default=None)
    parser.add_argument("--config", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    project_root = Path(args.project_root)
    market_root = Path(args.market_root) if args.market_root else _config_market_root(args.config)
    holder = None
    try:
        if args.dry_run:
            holder, isolated_root = _isolated_project_root(project_root)
            runtime_root = isolated_root
        else:
            runtime_root = project_root
        intraday_quotes = None
        if args.intraday_quotes:
            quote_payload = json.loads(Path(args.intraday_quotes).read_text(encoding="utf-8-sig"))
            intraday_quotes = quote_payload.get("quotes", []) if isinstance(quote_payload, dict) else quote_payload
            if not isinstance(intraday_quotes, list):
                raise ValueError("intraday quotes payload must be a list or an object with quotes")
        result = OpportunityRuntime(runtime_root).run_once(
            phase=args.phase,
            as_of=args.as_of,
            market_root=market_root,
            intraday_quotes=intraday_quotes,
        )
        if args.dry_run:
            result["dry_run"] = True
    except json.JSONDecodeError as exc:
        result = {"status": "stale", "phase": args.phase, "error": f"invalid JSON: {exc}"}
    except (OSError, ValueError, KeyError) as exc:
        result = {"status": "stale", "phase": args.phase, "error": str(exc)}
    finally:
        if holder is not None:
            holder.cleanup()
    if args.output:
        atomic_write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("status") in {"ok", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())

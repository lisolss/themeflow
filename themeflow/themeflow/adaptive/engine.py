from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.adaptive.scoring import evaluate_parameter_grid
from themeflow.core.archive import atomic_write_json, read_jsonl


def run_adaptive_backtest(
    samples_path: Path | str,
    output_dir: Path | str,
    grid: dict[str, list[Any]] | None = None,
    current_parameters: dict[str, Any] | None = None,
    windows: tuple[int, ...] = (20, 10, 5),
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    rows = [row for row in read_jsonl(samples_path) if isinstance(row, dict)]
    result = evaluate_parameter_grid(rows, grid=grid, current_parameters=current_parameters, windows=windows)
    run_id = "adaptive_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    recommendation = {
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples_path": str(samples_path),
        "windows": list(windows),
        "candidate_count": result["candidate_count"],
        "current_parameters": result["current_parameters"],
        "optimization_status": result.get("optimization_status", "valid"),
        "optimization_blockers": result.get("optimization_blockers", []),
        "optimization_risk_flags": result.get("optimization_risk_flags", []),
        "scoring_rows_count": result.get("scoring_rows_count", 0),
        "complete_rows_count": result.get("complete_rows_count", 0),
        "valid_candidate_count": result.get("valid_candidate_count", 0),
        "profiles": result["profiles"],
        "top_candidates": result["top_candidates"],
    }
    recommendation_path = output / "recommendation.json"
    candidates_path = output / "candidate_params.jsonl"
    atomic_write_json(recommendation_path, recommendation)
    candidates_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in result["candidates"]),
        encoding="utf-8",
    )
    return {
        "run_id": run_id,
        "samples_count": len(rows),
        "candidate_count": result["candidate_count"],
        "optimization_status": result.get("optimization_status", "valid"),
        "optimization_blockers": result.get("optimization_blockers", []),
        "optimization_risk_flags": result.get("optimization_risk_flags", []),
        "recommendation_path": str(recommendation_path),
        "candidate_params_path": str(candidates_path),
        "profiles": result["profiles"],
    }

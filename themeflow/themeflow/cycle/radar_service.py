from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from themeflow.cycle.engine import CycleCoordinator
from themeflow.cycle.models import CYCLE_STAGE_LABELS


class GuiCycleRadarService:
    """Read/action service for :8765 L1 Market Industry Cycle Radar."""

    def __init__(self, project_root: Path | str, config_path: Path | str | None = None) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path) if config_path else (self.project_root / "configs" / "themeflow.json")
        self.radar_path = self.project_root / "data" / "cycle" / "l1_radar_latest.json"

    def radar(self, *, stage: str = "ALL", archetype: str = "ALL", query: str = "") -> dict[str, Any]:
        if not self.radar_path.exists():
            return {
                "exists": False,
                "as_of_date": None,
                "generated_at": None,
                "total_tracks": 0,
                "stocks_loaded": 0,
                "mkt_breadth60": 0.0,
                "stage_counts": {},
                "stage_labels": CYCLE_STAGE_LABELS,
                "boards": {
                    "early_inflection": [],
                    "expansion_sustaining": [],
                    "cooling": [],
                    "priced_in": [],
                    "falsified": [],
                },
                "tracks": [],
            }
        try:
            payload = json.loads(self.radar_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        tracks = list(payload.get("tracks") or [])
        st_filter = str(stage or "ALL").strip()
        arc_filter = str(archetype or "ALL").strip().lower()
        q_filter = str(query or "").strip().casefold()

        filtered = []
        for row in tracks:
            if st_filter and st_filter.upper() != "ALL" and str(row.get("stage") or "") != st_filter:
                continue
            if arc_filter and arc_filter != "all" and str(row.get("archetype") or "").lower() != arc_filter:
                continue
            if q_filter:
                name_hit = q_filter in str(row.get("name") or "").casefold()
                leader_hit = any(
                    q_filter in str(ld.get("name") or "").casefold() or q_filter in str(ld.get("code") or "")
                    for ld in (row.get("core_leaders") or [])
                )
                if not name_hit and not leader_hit:
                    continue
            filtered.append(row)

        payload_out = {
            "exists": True,
            "as_of_date": payload.get("as_of_date"),
            "generated_at": payload.get("generated_at"),
            "phase": payload.get("phase"),
            "total_tracks": int(payload.get("total_tracks") or len(tracks)),
            "stocks_loaded": int(payload.get("stocks_loaded") or 0),
            "mkt_breadth60": float(payload.get("mkt_breadth60") or 0.0),
            "stage_counts": payload.get("stage_counts") or {},
            "stage_labels": payload.get("stage_labels") or CYCLE_STAGE_LABELS,
            "boards": payload.get("boards") or {},
            "v4_boards": payload.get("v4_boards") or {},
            "v4_ready_date": payload.get("v4_ready_date"),
            "e1_data_start": payload.get("e1_data_start"),
            "f10_data_source": payload.get("f10_data_source"),
            "purity_version": payload.get("purity_version"),
            "playbook_drift_warnings": payload.get("playbook_drift_warnings") or {},
            "tracks": filtered,
            "filtered_count": len(filtered),
        }
        return payload_out

    def promote_to_watch(self, track_name: str) -> dict[str, Any]:
        coord = CycleCoordinator(self.project_root, self.config_path)
        return coord.promote_to_watch(track_name)

    def refresh_radar(self, *, sync_bars: bool = False) -> dict[str, Any]:
        coord = CycleCoordinator(self.project_root, self.config_path)
        res = coord.run_daily(
            phase="manual_gui_refresh",
            with_weekly_delta=False,
            with_weekly_delta_auto=False,
            use_llm=False,
            sync_missing_bars=sync_bars,
            sync_hf=False,
        )
        return {"ok": True, "summary": res, "radar": self.radar()}

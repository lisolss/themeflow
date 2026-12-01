from __future__ import annotations

from pathlib import Path

from themeflow.core.archive import atomic_write_json


class ReportArchive:
    def __init__(self, reports_root: Path | str):
        self.reports_root = Path(reports_root)

    def write_daily_snapshot(self, day: str, phase: str, payload: dict) -> Path:
        path = self.reports_root / "daily" / day / f"snapshot_{phase}.json"
        return atomic_write_json(path, payload)

    def write_intraday_snapshot(self, day: str, hhmm: str, payload: dict) -> Path:
        path = self.reports_root / "intraday" / day / hhmm / "snapshot.json"
        return atomic_write_json(path, payload)

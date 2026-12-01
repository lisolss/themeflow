from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ThemeFlowConfig:
    project_root: Path
    data_root: Path
    reports_root: Path
    market_root: Path
    info_root: Path

    @classmethod
    def default(cls, project_root: Path | str) -> "ThemeFlowConfig":
        root = Path(project_root)
        return cls(
            project_root=root,
            data_root=root / "data",
            reports_root=root / "reports",
            market_root=Path(r"F:\share\trade_data\market"),
            info_root=Path(r"F:\share\trade_data\info"),
        )

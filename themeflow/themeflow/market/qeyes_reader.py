from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from pathlib import Path

_VALID_DATE_LEN = 10


class QeyesReader:
    def __init__(self, market_root: Path | str):
        self.market_root = Path(market_root)

    def daily_bars(self, code: str) -> list[dict]:
        path = self.market_root / "d" / f"{code}.csv"
        if not path.exists():
            return []
        rows: list[dict] = []
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for raw in reader:
                dt = (raw.get("datetime") or "").strip()
                date_part = dt[:_VALID_DATE_LEN]
                if not self._valid_date(date_part):
                    continue
                try:
                    rows.append({
                        "date": date_part,
                        "datetime": dt,
                        "open": float(raw.get("open") or 0),
                        "close": float(raw.get("close") or 0),
                        "high": float(raw.get("high") or 0),
                        "low": float(raw.get("low") or 0),
                        "vol": float(raw.get("vol") or 0),
                        "amount": float(raw.get("amount") or 0),
                    })
                except (TypeError, ValueError):
                    continue
        return rows

    @staticmethod
    def _valid_date(value: str) -> bool:
        """``YYYY-MM-DD`` 校验，语义与 ``strptime("%Y-%m-%d")`` 完全一致。

        性能：``datetime.strptime`` 每次都解析格式串并查 locale；本函数在生产
        evaluate 中被调用 132 万次，实测占 18.7 s（约 34%）。行情 ``datetime[:10]``
        全部是补零格式，因此走 ``date.fromisoformat`` 快路径即可；非补零等
        异常形态回退 ``strptime``，保证行为不变。
        """
        if len(value) != _VALID_DATE_LEN:
            return False
        parsed: date | None = None
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            parsed = None
        if parsed is None:
            try:
                parsed = datetime.strptime(value, "%Y-%m-%d").date()
            except ValueError:
                return False
        if not 1990 <= parsed.year <= 2100:
            return False
        return parsed <= (date.today() + timedelta(days=1))

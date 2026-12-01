from __future__ import annotations

import csv
import hashlib
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.market.universe import MarketUniverse
from themeflow.schemas import LimitUpStructure, SentimentCycle


class LimitStructureReader:
    def __init__(self, market_root: Path | str, min_valid_codes: int = 3000, real_sidecar_root: Path | str | None = None):
        self.market_root = Path(market_root)
        self.min_valid_codes = int(min_valid_codes)
        self.real_sidecar_root = Path(real_sidecar_root) if real_sidecar_root else None
        self._universe = MarketUniverse.from_market_root(self.market_root) if (self.market_root / "stock_list_tdx.cvs").exists() else None

    def read_daily_structure(self, date: str) -> LimitUpStructure:
        real = self._real_structure_for_date(date)
        if real is not None:
            return real
        rows = self._structures_for_dates({date})
        return rows.get(date) or self._empty(date, "missing_date", self.market_root / "d")

    def read_range(self, start: str, end: str) -> list[LimitUpStructure]:
        rows = self._structures_for_range(start, end)
        rows.update(self._real_structures_for_range(start, end, daily_rows=rows))
        return [rows[day] for day in sorted(rows)]

    def _structures_for_dates(self, dates: set[str]) -> dict[str, LimitUpStructure]:
        daily_root = self.market_root / "d"
        if not daily_root.exists():
            return {day: self._empty(day, "missing_daily_root", daily_root) for day in dates}

        builders: dict[str, dict[str, Any]] = {
            day: {
                "limit_up_codes": [],
                "sealed_codes": [],
                "exploded_codes": [],
                "limit_down_codes": [],
                "board_height_by_code": {},
                "turnover_total": 0.0,
                "tradable_count": 0,
            }
            for day in dates
        }

        for path in sorted(daily_root.glob("*.csv")):
            code = _normalize_code(path.stem)
            if not code or not self._is_tradable_stock(code):
                continue
            rows = _valid_daily_rows(path)
            if not rows:
                continue
            streak = 0
            for row in rows:
                is_limited = _is_limit_up(code, row)
                if is_limited:
                    streak += 1
                else:
                    streak = 0
                day = str(row["date"])
                if day not in builders:
                    continue
                builder = builders[day]
                builder["tradable_count"] += 1
                builder["turnover_total"] += float(row.get("amount") or 0.0)
                if is_limited:
                    builder["limit_up_codes"].append(code)
                    builder["board_height_by_code"][code] = max(1, streak)
                    if _sealed_limit_up(code, row):
                        builder["sealed_codes"].append(code)
                    else:
                        builder["exploded_codes"].append(code)
                if _is_limit_down(code, row):
                    builder["limit_down_codes"].append(code)

        result: dict[str, LimitUpStructure] = {}
        for day, builder in builders.items():
            tradable_count = int(builder["tradable_count"])
            if tradable_count <= 0:
                result[day] = self._empty(day, "missing_date", daily_root)
                continue
            board_height_by_code = dict(builder["board_height_by_code"])
            quality = "partial" if tradable_count >= self.min_valid_codes else "insufficient"
            result[day] = LimitUpStructure(
                date=day,
                limit_up_codes=sorted(builder["limit_up_codes"]),
                board_height_by_code=dict(sorted(board_height_by_code.items())),
                board_distribution=dict(sorted(Counter(board_height_by_code.values()).items())),
                sealed_codes=sorted(builder["sealed_codes"]),
                exploded_codes=sorted(builder["exploded_codes"]),
                limit_down_codes=sorted(builder["limit_down_codes"]),
                turnover_total=float(builder["turnover_total"]),
                tradable_count=tradable_count,
                data_quality=quality,
                missing_reason=None if quality == "partial" else "low_valid_code_coverage",
                source_path=str(daily_root),
                source_fingerprint=_fingerprint(daily_root),
                as_of=_now_iso(),
                is_proxy=True,
            )
        return result

    def _structures_for_range(self, start: str, end: str) -> dict[str, LimitUpStructure]:
        daily_root = self.market_root / "d"
        if not daily_root.exists():
            return {}

        builders: dict[str, dict[str, Any]] = {}
        for path in sorted(daily_root.glob("*.csv")):
            code = _normalize_code(path.stem)
            if not code or not self._is_tradable_stock(code):
                continue
            rows = _valid_daily_rows(path)
            if not rows:
                continue
            streak = 0
            for row in rows:
                is_limited = _is_limit_up(code, row)
                if is_limited:
                    streak += 1
                else:
                    streak = 0
                day = str(row["date"])
                if day < start or day > end:
                    continue
                builder = builders.setdefault(day, {
                    "limit_up_codes": [],
                    "sealed_codes": [],
                    "exploded_codes": [],
                    "limit_down_codes": [],
                    "board_height_by_code": {},
                    "turnover_total": 0.0,
                    "tradable_count": 0,
                })
                builder["tradable_count"] += 1
                builder["turnover_total"] += float(row.get("amount") or 0.0)
                if is_limited:
                    builder["limit_up_codes"].append(code)
                    builder["board_height_by_code"][code] = max(1, streak)
                    if _sealed_limit_up(code, row):
                        builder["sealed_codes"].append(code)
                    else:
                        builder["exploded_codes"].append(code)
                if _is_limit_down(code, row):
                    builder["limit_down_codes"].append(code)

        result: dict[str, LimitUpStructure] = {}
        for day, builder in builders.items():
            tradable_count = int(builder["tradable_count"])
            board_height_by_code = dict(builder["board_height_by_code"])
            quality = "partial" if tradable_count >= self.min_valid_codes else "insufficient"
            result[day] = LimitUpStructure(
                date=day,
                limit_up_codes=sorted(builder["limit_up_codes"]),
                board_height_by_code=dict(sorted(board_height_by_code.items())),
                board_distribution=dict(sorted(Counter(board_height_by_code.values()).items())),
                sealed_codes=sorted(builder["sealed_codes"]),
                exploded_codes=sorted(builder["exploded_codes"]),
                limit_down_codes=sorted(builder["limit_down_codes"]),
                turnover_total=float(builder["turnover_total"]),
                tradable_count=tradable_count,
                data_quality=quality,
                missing_reason=None if quality == "partial" else "low_valid_code_coverage",
                source_path=str(daily_root),
                source_fingerprint=_fingerprint(daily_root),
                as_of=_now_iso(),
                is_proxy=True,
            )
        return result

    def _empty(self, date: str, reason: str, source: Path) -> LimitUpStructure:
        return LimitUpStructure(
            date=date,
            data_quality="missing",
            missing_reason=reason,
            source_path=str(source),
            source_fingerprint=_fingerprint(source),
            as_of=_now_iso(),
            is_proxy=True,
        )

    def _is_tradable_stock(self, code: str) -> bool:
        if self._universe is None:
            return True
        asset = self._universe.get(code)
        if asset is None:
            return False
        if asset.asset_type != "stock":
            return False
        return "non_a_share" not in asset.risk_flags and "delisting" not in asset.risk_flags

    def _real_structure_for_date(self, date: str) -> LimitUpStructure | None:
        if self.real_sidecar_root is None:
            return None
        sidecar_path = _real_sidecar_path(self.real_sidecar_root, date)
        if not sidecar_path.exists():
            return None
        daily = self._structures_for_dates({date}).get(date)
        return _structure_from_real_limit_pool(
            sidecar_path,
            date,
            min_valid_codes=self.min_valid_codes,
            daily_fallback=daily,
        )

    def _real_structures_for_range(
        self,
        start: str,
        end: str,
        daily_rows: dict[str, LimitUpStructure],
    ) -> dict[str, LimitUpStructure]:
        if self.real_sidecar_root is None or not self.real_sidecar_root.exists():
            return {}
        result: dict[str, LimitUpStructure] = {}
        for path in sorted(self.real_sidecar_root.glob("*.csv")):
            day = _date_from_real_sidecar_name(path.stem)
            if not day or day < start or day > end:
                continue
            result[day] = _structure_from_real_limit_pool(
                path,
                day,
                min_valid_codes=self.min_valid_codes,
                daily_fallback=daily_rows.get(day),
            )
        return result


class SentimentCycleCalculator:
    def __init__(self, lookback: int = 5):
        self.lookback = max(1, int(lookback))

    def calculate(self, structures: list[LimitUpStructure]) -> SentimentCycle:
        usable = [item for item in structures[-self.lookback:] if item.data_quality in {"partial", "complete"} and item.tradable_count > 0]
        if not usable:
            date = structures[-1].date if structures else ""
            return SentimentCycle(
                date=date,
                data_quality="insufficient",
                missing_reason="no_usable_structures",
                as_of=_now_iso(),
                is_proxy=True,
            )

        limit_up_rate = _avg([item.limit_up_count / max(1, item.tradable_count) for item in usable])
        explode_rate = _avg([item.exploded_count / max(1, item.limit_up_count) for item in usable])
        board_premium = min(_avg([item.board_height for item in usable]) / 10.0, 1.0)
        money_effect = _avg([(item.limit_up_count - item.limit_down_count) / max(1, item.tradable_count) for item in usable])
        score = (
            min(_avg([item.limit_up_count for item in usable]) / 250.0, 1.0) * 0.35
            + (1.0 - min(explode_rate, 1.0)) * 0.25
            + board_premium * 0.20
            + max(min((money_effect + 0.02) / 0.08, 1.0), 0.0) * 0.20
        )
        trend = _trend([item.limit_up_count for item in usable])
        phase = _phase(score, trend)
        quality = "partial" if any(item.data_quality == "partial" for item in usable) else "complete"
        return SentimentCycle(
            date=usable[-1].date,
            phase=phase,
            score=round(score, 6),
            limit_up_rate=round(limit_up_rate, 6),
            explode_rate=round(explode_rate, 6),
            board_premium=round(board_premium, 6),
            money_effect=round(money_effect, 6),
            trend=trend,
            data_quality=quality,
            source_fingerprint=";".join(item.source_fingerprint or "" for item in usable if item.source_fingerprint),
            as_of=_now_iso(),
            is_proxy=any(item.is_proxy for item in usable),
        )


def _valid_daily_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in _read_csv(path):
        day = str(raw.get("datetime") or "")[:10]
        if not _valid_date(day):
            continue
        try:
            close = float(raw.get("close") or 0.0)
            high = float(raw.get("high") or 0.0)
            low = float(raw.get("low") or 0.0)
            pre_close = float(raw.get("pre_close") or 0.0)
            amount = float(raw.get("amount") or 0.0)
        except (TypeError, ValueError):
            continue
        if close <= 0 or high <= 0 or low <= 0 or pre_close <= 0:
            continue
        rows.append({"date": day, "close": close, "high": high, "low": low, "pre_close": pre_close, "amount": amount})
    return rows


def _read_csv(path: Path) -> list[dict[str, str]]:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as fh:
                return [dict(row) for row in csv.DictReader(fh)]
        except UnicodeDecodeError:
            continue
        except OSError:
            return []
    return []


def _real_sidecar_path(root: Path, date: str) -> Path:
    compact = str(date).replace("-", "")
    direct = root / f"{compact}.csv"
    if direct.exists():
        return direct
    return root / f"{date}.csv"


def _date_from_real_sidecar_name(value: str) -> str:
    text = str(value or "").strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if _valid_date(text[:10]):
        return text[:10]
    return ""


def _structure_from_real_limit_pool(
    path: Path,
    date: str,
    *,
    min_valid_codes: int,
    daily_fallback: LimitUpStructure | None = None,
) -> LimitUpStructure:
    rows = _read_csv(path)
    limit_up_codes: list[str] = []
    sealed_codes: list[str] = []
    exploded_codes: list[str] = []
    board_height_by_code: dict[str, int] = {}
    turnover_total = 0.0
    for row in rows:
        code = _normalize_code(row.get("代码") or row.get("code"))
        if not code:
            continue
        limit_up_codes.append(code)
        board_height_by_code[code] = max(1, _int_value(row.get("连板数") or row.get("board_height") or row.get("height")))
        turnover_total += _float_value(row.get("成交额") or row.get("amount"))
        exploded_count = _int_value(row.get("炸板次数") or row.get("explode_count") or row.get("opened_times"))
        if exploded_count > 0:
            exploded_codes.append(code)
        else:
            sealed_codes.append(code)
    limit_down_codes = list(daily_fallback.limit_down_codes) if daily_fallback is not None else []
    tradable_count = daily_fallback.tradable_count if daily_fallback is not None and daily_fallback.tradable_count > 0 else min_valid_codes
    if daily_fallback is not None and turnover_total <= 0:
        turnover_total = daily_fallback.turnover_total
    data_quality = "complete" if path.exists() else "missing"
    return LimitUpStructure(
        date=date,
        limit_up_codes=sorted(set(limit_up_codes)),
        board_height_by_code=dict(sorted(board_height_by_code.items())),
        board_distribution=dict(sorted(Counter(board_height_by_code.values()).items())),
        sealed_codes=sorted(set(sealed_codes)),
        exploded_codes=sorted(set(exploded_codes)),
        limit_down_codes=sorted(set(limit_down_codes)),
        turnover_total=float(turnover_total),
        tradable_count=int(tradable_count),
        data_quality=data_quality,
        missing_reason=None if data_quality == "complete" else "real_limit_pool_missing",
        source_path=str(path),
        source_fingerprint=_fingerprint(path),
        as_of=_now_iso(),
        is_proxy=False,
    )


def _int_value(value: object) -> int:
    try:
        return int(float(str(value or "").strip()))
    except (TypeError, ValueError):
        return 0


def _float_value(value: object) -> float:
    try:
        return float(str(value or "").strip())
    except (TypeError, ValueError):
        return 0.0


def _valid_date(value: str) -> bool:
    if len(value) != 10:
        return False
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    if not 1990 <= parsed.year <= 2100:
        return False
    return parsed.date() <= (datetime.now().date() + timedelta(days=1))


def _normalize_code(value: object) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits.zfill(6)[:6] if digits else ""


def _limit_ratio(code: str) -> float:
    if code.startswith(("688", "300")):
        return 0.20
    return 0.10


def _limit_up_price(code: str, row: dict[str, Any]) -> float:
    return round(float(row["pre_close"]) * (1.0 + _limit_ratio(code)), 2)


def _limit_down_price(code: str, row: dict[str, Any]) -> float:
    return round(float(row["pre_close"]) * (1.0 - _limit_ratio(code)), 2)


def _is_limit_up(code: str, row: dict[str, Any]) -> bool:
    price = _limit_up_price(code, row)
    return float(row["high"]) >= price or float(row["close"]) >= price


def _sealed_limit_up(code: str, row: dict[str, Any]) -> bool:
    return float(row["close"]) >= _limit_up_price(code, row)


def _is_limit_down(code: str, row: dict[str, Any]) -> bool:
    price = _limit_down_price(code, row)
    return float(row["low"]) <= price or float(row["close"]) <= price


def _fingerprint(path: Path) -> str:
    if not path.exists():
        return ""
    stat = path.stat()
    payload = f"{path}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _trend(values: list[int]) -> str:
    if len(values) < 2:
        return "stable"
    delta = values[-1] - values[0]
    if delta > 5:
        return "up"
    if delta < -5:
        return "down"
    return "stable"


def _phase(score: float, trend: str) -> str:
    if score < 0.40:
        return "ice_point"
    if score < 0.55 and trend == "up":
        return "warming"
    if score >= 0.72:
        return "euphoria"
    if trend == "down":
        return "retreat"
    return "neutral"

"""ThemeFlow Cycle V4.2: Strictly PIT public-fund institutional positioning gauge.

Measures institutional holdings crowding / under-ownership using quarterly mutual fund top-10
holdings (`ak.fund_report_stock_cninfo`), cached locally in `data/cycle/fund_holdings_cache.json`.

Strict PIT statutory availability:
- Q1 (YYYY-03-31) -> visible from YYYY-04-25 (15 trading days after quarter end)
- Q2 (YYYY-06-30) -> visible from YYYY-07-25
- Q3 (YYYY-09-30) -> visible from YYYY-10-25
- Q4 (YYYY-12-31) -> visible from (YYYY+1)-01-25

Network calls happen ONLY inside `sync_fund_holdings_cache()`; `FundPositioningGauge` is 100% offline.
"""
from __future__ import annotations

import json
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json

SCHEMA_VERSION = "fund_holdings_pit_v1"


def quarter_available_date(quarter_end: str) -> str:
    """Statutory PIT visibility date for China mutual fund quarterly reports (15 trading days post-quarter)."""
    q = str(quarter_end or "")[:10]
    y = int(q[:4])
    md = q[5:10]
    if md == "03-31":
        return f"{y:04d}-04-25"
    if md == "06-30":
        return f"{y:04d}-07-25"
    if md == "09-30":
        return f"{y:04d}-10-25"
    return f"{y + 1:04d}-01-25"


def recent_quarter_ends(as_of: date | None = None, count: int = 12) -> list[str]:
    """Return the most recent `count` quarter-end dates (YYYY-MM-DD) whose statutory filing window has passed."""
    ref = as_of or date.today()
    cands: list[str] = []
    for y in range(ref.year, ref.year - (count // 4) - 3, -1):
        for md in ("12-31", "09-30", "06-30", "03-31"):
            qe = f"{y:04d}-{md}"
            if quarter_available_date(qe) <= ref.isoformat():
                cands.append(qe)
                if len(cands) >= count:
                    return list(reversed(cands))
    return list(reversed(cands))


def _call_with_timeout(fn, timeout_s: float):
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["v"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["e"] = exc

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        raise TimeoutError(f"timeout after {timeout_s:.0f}s")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def cache_path(project_root: Path | str) -> Path:
    return Path(project_root) / "data" / "cycle" / "fund_holdings_cache.json"


def sync_fund_holdings_cache(
    project_root: Path | str,
    *,
    quarters: int = 12,
    force: bool = False,
    timeout_s: float = 45.0,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Sync quarterly mutual fund stock holdings via akshare into `data/cycle/fund_holdings_cache.json`."""
    fp = cache_path(project_root)
    existing: dict[str, Any] = {}
    if fp.exists() and not force:
        try:
            raw = json.loads(fp.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and isinstance(raw.get("quarters"), dict):
                existing = dict(raw["quarters"])
        except (OSError, ValueError):
            existing = {}

    targets = recent_quarter_ends(as_of=as_of, count=quarters)
    to_fetch = [q for q in targets if force or q not in existing]
    summary: dict[str, Any] = {
        "targets": targets,
        "cached": [q for q in targets if q in existing],
        "fetched": [],
        "errors": {},
    }
    if not to_fetch:
        summary["total_quarters"] = len(existing)
        return summary

    try:
        import akshare as ak  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        summary["errors"]["akshare"] = repr(exc)
        summary["total_quarters"] = len(existing)
        return summary

    for qe in to_fetch:
        q_arg = qe.replace("-", "")
        try:
            df = _call_with_timeout(lambda d=q_arg: ak.fund_report_stock_cninfo(date=d), timeout_s)
            if df is None or len(df) == 0:
                summary["errors"][qe] = "empty dataframe"
                continue
            stocks: dict[str, dict[str, Any]] = {}
            total_mv = 0.0
            for rec in df.to_dict("records"):
                code = str(rec.get("股票代码") or "").strip().zfill(6)
                if len(code) != 6 or not code.isdigit():
                    continue
                try:
                    mv = float(rec.get("持股总市值") or 0.0)
                except (TypeError, ValueError):
                    mv = 0.0
                try:
                    funds = int(float(rec.get("基金覆盖家数") or 0))
                except (TypeError, ValueError):
                    funds = 0
                if mv <= 0.0:
                    continue
                stocks[code] = {"mv_wan": round(mv, 2), "funds": funds}
                total_mv += mv
            if not stocks or total_mv <= 0.0:
                summary["errors"][qe] = "no valid holdings"
                continue
            existing[qe] = {
                "quarter_end": qe,
                "available_date": quarter_available_date(qe),
                "total_mv_wan": round(total_mv, 2),
                "stock_count": len(stocks),
                "stocks": stocks,
            }
            summary["fetched"].append(qe)
        except Exception as exc:  # noqa: BLE001
            summary["errors"][qe] = repr(exc)[:200]

    payload = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "quarters": {k: existing[k] for k in sorted(existing.keys())},
    }
    atomic_write_json(fp, payload)
    summary["total_quarters"] = len(existing)
    return summary


class FundPositioningGauge:
    """Strictly offline PIT reader for mutual fund track weights, overweight ratios, and 3Y percentiles."""

    def __init__(self, project_root: Path | str) -> None:
        self.fp = cache_path(project_root)
        self._quarters: list[dict[str, Any]] | None = None

    def _ensure_loaded(self) -> None:
        if self._quarters is not None:
            return
        self._quarters = []
        if not self.fp.exists():
            return
        try:
            raw = json.loads(self.fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        qmap = raw.get("quarters") if isinstance(raw, dict) else None
        if not isinstance(qmap, dict):
            return
        rows = [v for v in qmap.values() if isinstance(v, dict) and v.get("available_date") and v.get("stocks")]
        rows.sort(key=lambda r: (str(r["available_date"]), str(r.get("quarter_end") or "")))
        self._quarters = rows

    @property
    def loaded_quarters(self) -> list[str]:
        self._ensure_loaded()
        return [str(q.get("quarter_end") or "") for q in (self._quarters or [])]

    def evaluate_track(
        self,
        codes: list[str],
        as_of_date: str,
        *,
        track_mcap_share_pct: float | None = None,
    ) -> dict[str, Any]:
        """Return PIT institutional fund positioning metrics for `codes` at `as_of_date`."""
        self._ensure_loaded()
        visible = [q for q in (self._quarters or []) if str(q["available_date"]) <= as_of_date]
        if not visible or not codes:
            return {
                "has_data": False,
                "latest_quarter": None,
                "available_date": None,
                "quarters_count": 0,
                "fund_weight_pct": None,
                "fund_weight_qoq_pct": None,
                "fund_overweight_ratio": None,
                "fund_pct_3y": None,
                "fund_mv_yi": None,
                "fund_holder_max": 0,
                "positioning_label": "无公募持仓数据",
            }

        code_set = {str(c).strip().zfill(6) for c in codes if str(c).strip()}
        recent_vis = visible[-12:]
        weights: list[float] = []
        cur_mv_wan = 0.0
        cur_holder_max = 0
        for idx, q in enumerate(recent_vis):
            stocks = q.get("stocks") or {}
            tot_mv = float(q.get("total_mv_wan") or 0.0)
            mv_sum = 0.0
            h_max = 0
            for c in code_set:
                rec = stocks.get(c)
                if not rec:
                    continue
                mv_sum += float(rec.get("mv_wan") or 0.0)
                f_cnt = int(rec.get("funds") or 0)
                if f_cnt > h_max:
                    h_max = f_cnt
            wt = (mv_sum / tot_mv * 100.0) if tot_mv > 0.0 else 0.0
            weights.append(wt)
            if idx == len(recent_vis) - 1:
                cur_mv_wan = mv_sum
                cur_holder_max = h_max

        cur_w = weights[-1]
        prev_w = weights[-2] if len(weights) >= 2 else None
        qoq = (cur_w - prev_w) if prev_w is not None else None
        pct_3y = (
            sum(1 for w in weights if w <= cur_w) / len(weights)
            if len(weights) >= 4
            else None
        )
        overweight: float | None = None
        if track_mcap_share_pct is not None and float(track_mcap_share_pct) > 0.05:
            overweight = cur_w / float(track_mcap_share_pct)

        if (overweight is not None and overweight <= 0.50) or (
            pct_3y is not None and pct_3y <= 0.25 and (overweight is None or overweight < 1.0)
        ):
            label = "机构极致低配"
        elif (overweight is not None and overweight <= 0.85) or (
            pct_3y is not None and pct_3y <= 0.40 and (overweight is None or overweight < 1.15)
        ):
            label = "机构低配"
        elif (overweight is not None and overweight >= 1.80) or (
            pct_3y is not None and pct_3y >= 0.85 and (overweight is None or overweight >= 1.20)
        ):
            label = "机构重仓拥挤"
        else:
            label = "机构标配"

        latest = recent_vis[-1]
        return {
            "has_data": True,
            "latest_quarter": str(latest.get("quarter_end") or ""),
            "available_date": str(latest.get("available_date") or ""),
            "quarters_count": len(recent_vis),
            "fund_weight_pct": round(cur_w, 3),
            "fund_weight_qoq_pct": round(qoq, 3) if qoq is not None else None,
            "fund_overweight_ratio": round(overweight, 2) if overweight is not None else None,
            "fund_pct_3y": round(pct_3y, 4) if pct_3y is not None else None,
            "fund_mv_yi": round(cur_mv_wan / 10000.0, 1),
            "fund_holder_max": cur_holder_max,
            "positioning_label": label,
        }

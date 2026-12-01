from __future__ import annotations

import json
import math
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from themeflow.cycle.models import ExpectationRung, TrackDefinition

_HALF_LIFE_BY_SIGNAL_TYPE: dict[str, float] = {
    "earnings_up": 60.0,
    "earnings_down": 60.0,
    "policy_positive": 30.0,
    "policy_negative": 30.0,
    "industry_trend": 30.0,
    "company_event": 21.0,
    "macro_positive": 14.0,
    "macro_negative": 14.0,
    "capital_flow": 7.0,
    "geopolitical": 10.0,
    "other": 7.0,
}

_CATALYST_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("供给收缩/出清", ("减产", "停产", "检修", "出清", "反内卷", "产能去化", "产能退出", "限产", "整合")),
    ("价格/景气底拐点", ("涨价", "提价", "调价", "止跌", "反弹", "报价上调", "运价", "猪价", "均价")),
    ("订单/排产/CapEx", ("订单", "中标", "排产", "资本开支", "capex", "加单", "满产", "交付", "放量")),
    ("政策/技术奇点", ("政策", "补贴", "专项", "获批", "临床", "bd", "license", "突破", "商业化", "标准")),
    ("业绩预告/兑现", ("预增", "扭亏", "业绩", "指引", "净利", "毛利率")),
)


class LeadingInfoAnalyzer:
    """Read-only expectation analyzer over hyty beliefs, parsed reports, and rolling signals."""

    def __init__(self, info_root: Path | str | None, project_root: Path | str | None = None) -> None:
        self.info_root = Path(info_root) if info_root else None
        self.project_root = Path(project_root) if project_root else None
        self._belief_cache: dict[str, dict[str, Any]] = {}
        self._beliefs_loaded = False
        self._signals_by_day: dict[str, list[dict[str, Any]]] | None = None
        self._signals_by_term: dict[str, list[tuple[str, dict[str, Any]]]] | None = None
        self._reports_cache: dict[str, list[dict[str, Any]]] = {}

    def _load_beliefs(self) -> None:
        if self._beliefs_loaded:
            return
        self._beliefs_loaded = True
        if not self.info_root:
            return
        b_dir = self.info_root / "belief"
        if not b_dir.exists():
            return
        for fp in b_dir.glob("*.json"):
            try:
                payload = json.loads(fp.read_text(encoding="utf-8-sig"))
                if isinstance(payload, dict):
                    self._belief_cache[fp.stem] = payload
            except (OSError, json.JSONDecodeError):
                continue

    def _ensure_signals_index(self) -> dict[str, list[dict[str, Any]]]:
        if self._signals_by_day is not None:
            return self._signals_by_day
        index: dict[str, list[dict[str, Any]]] = {}
        if not self.info_root:
            self._signals_by_day = index
            return index
        sig_dir = self.info_root / "signals"
        if not sig_dir.exists():
            self._signals_by_day = index
            return index
        for fp in sorted(sig_dir.glob("*.json")):
            day = fp.stem
            if len(day) != 10:
                continue
            try:
                raw = json.loads(fp.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            items = raw.get("signals", raw) if isinstance(raw, dict) else raw
            if not isinstance(items, list):
                continue
            compact_rows: list[dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                imp = int(item.get("importance") or 1)
                if imp < 2:
                    continue
                compact_rows.append({
                    "industries": list(item.get("industries") or []),
                    "concepts": list(item.get("concepts") or []),
                    "importance": imp,
                    "confidence": int(item.get("confidence") or 1),
                    "signal_type": str(item.get("signal_type") or "other"),
                    "signal_direction": str(item.get("signal_direction") or "neutral"),
                    "summary_cn": str(item.get("summary_cn") or item.get("title") or "")[:200],
                })
            if compact_rows:
                index[day] = compact_rows
        self._signals_by_day = index
        by_term: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for day, day_items in index.items():
            for item in day_items:
                seen_t: set[str] = set()
                for field in ("industries", "concepts"):
                    for val in item.get(field) or []:
                        tkey = str(val or "").strip().casefold()
                        if tkey and tkey not in seen_t:
                            seen_t.add(tkey)
                            by_term.setdefault(tkey, []).append((day, item))
        self._signals_by_term = by_term
        return index

    def _load_signals_for_aliases(self, alias_keys: set[str], as_of_date: str, lookback_days: int = 60) -> list[dict[str, Any]]:
        if not self.info_root or not alias_keys:
            return []
        try:
            end_d = date.fromisoformat(as_of_date)
        except ValueError:
            return []
        start_s = (end_d - timedelta(days=lookback_days)).isoformat()
        self._ensure_signals_index()
        by_term = self._signals_by_term or {}
        seen_ids: set[int] = set()
        rows: list[dict[str, Any]] = []
        for term in alias_keys:
            for day, item in by_term.get(term, ()):
                if day < start_s or day > as_of_date:
                    continue
                oid = id(item)
                if oid in seen_ids:
                    continue
                seen_ids.add(oid)
                age = (end_d - date.fromisoformat(day)).days
                rows.append({**item, "_signal_day": day, "_age_days": age})
        return rows

    def _load_recent_reports(self, as_of_date: str, lookback_days: int = 21) -> list[dict[str, Any]]:
        cache_key = f"{as_of_date}:{lookback_days}"
        if cache_key in self._reports_cache:
            return self._reports_cache[cache_key]
        if not self.info_root:
            self._reports_cache[cache_key] = []
            return []
        rp_root = self.info_root / "reports_parsed"
        if not rp_root.exists():
            self._reports_cache[cache_key] = []
            return []
        try:
            end_d = date.fromisoformat(as_of_date)
        except ValueError:
            self._reports_cache[cache_key] = []
            return []
        start_s = (end_d - timedelta(days=lookback_days)).isoformat()
        docs: list[dict[str, Any]] = []
        for sub in sorted(rp_root.iterdir()):
            if not sub.is_dir() or len(sub.name) != 10 or sub.name < start_s or sub.name > as_of_date:
                continue
            for fp in sub.glob("*.json"):
                try:
                    data = json.loads(fp.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(data, dict):
                    data["_parsed_day"] = sub.name
                    docs.append(data)
        self._reports_cache[cache_key] = docs
        return docs

    def belief_for(self, track: TrackDefinition, as_of_date: str) -> dict[str, Any]:
        self._load_beliefs()
        for alias in track.aliases or [track.name]:
            b = self._belief_cache.get(alias)
            if isinstance(b, dict):
                upd = str(b.get("update_date") or "")[:10]
                if not upd or upd <= as_of_date:
                    return b
        return {}

    def analyze_track(
        self,
        track: TrackDefinition,
        *,
        as_of_date: str,
        f10_summary: dict[str, Any],
        market_metrics: dict[str, Any],
        include_reports: bool = True,
    ) -> dict[str, Any]:
        """Compute time-decayed 30d/60d leading expectation signals and rung."""
        alias_keys = {a.casefold() for a in (track.aliases or [track.name]) if a}
        belief = self.belief_for(track, as_of_date)
        signals = self._load_signals_for_aliases(alias_keys, as_of_date, lookback_days=60)
        reports_60 = self._load_recent_reports(as_of_date, lookback_days=60) if include_reports else []

        recent_pos = 0.0
        recent_neg = 0.0
        prev_pos = 0.0
        prev_neg = 0.0
        sig_bull_30 = 0
        sig_bear_30 = 0
        sig_bull_prev30 = 0
        sig_bear_prev30 = 0
        matched_signals: list[dict[str, Any]] = []
        catalyst_hits: dict[str, int] = {}

        for sig in signals:
            if not _signal_matches_track(sig, alias_keys):
                continue
            imp = int(sig.get("importance") or 1)
            conf = int(sig.get("confidence") or 1)
            if imp < 2:
                continue
            stype = str(sig.get("signal_type") or "other")
            half_life = _HALF_LIFE_BY_SIGNAL_TYPE.get(stype, 14.0)
            age = max(0, int(sig.get("_age_days") or 0))
            decay = math.pow(0.5, age / half_life)
            weight = (imp * 0.5 + conf * 0.3) * decay
            direction = str(sig.get("signal_direction") or "neutral").casefold()
            if direction == "bullish":
                if age <= 30:
                    recent_pos += weight
                    sig_bull_30 += 1
                else:
                    prev_pos += weight
                    sig_bull_prev30 += 1
            elif direction == "bearish":
                if age <= 30:
                    recent_neg += weight
                    sig_bear_30 += 1
                else:
                    prev_neg += weight
                    sig_bear_prev30 += 1

            text = str(sig.get("summary_cn") or sig.get("title") or "").strip()
            low_text = text.casefold()
            for cat_label, terms in _CATALYST_RULES:
                if any(t in low_text for t in terms):
                    catalyst_hits[cat_label] = catalyst_hits.get(cat_label, 0) + 1
            if imp >= 3 and age <= 21:
                matched_signals.append({
                    "date": sig.get("_signal_day"),
                    "type": stype,
                    "direction": direction,
                    "importance": imp,
                    "summary": text[:200],
                })

        matched_reports: list[dict[str, Any]] = []
        rep_30_tot = 0
        rep_30_bull = 0
        rep_prev30_tot = 0
        try:
            end_d_obj = date.fromisoformat(as_of_date)
        except ValueError:
            end_d_obj = None
        for rep in reports_60:
            if not _report_matches_track(rep, alias_keys):
                continue
            pday = str(rep.get("_parsed_day") or rep.get("report_date") or "")[:10]
            trend = rep.get("industry_trend") if isinstance(rep.get("industry_trend"), dict) else {}
            rdir = str(trend.get("direction") or "neutral").casefold()
            is_rep_bull = rdir in {"up", "uptrend", "bullish", "positive", "improving", "reversal_up"}
            age_rep = 0
            if end_d_obj and len(pday) == 10:
                try:
                    age_rep = (end_d_obj - date.fromisoformat(pday)).days
                except ValueError:
                    age_rep = 0
            if age_rep <= 30:
                rep_30_tot += 1
                if is_rep_bull:
                    rep_30_bull += 1
                if age_rep <= 21:
                    matched_reports.append({
                        "date": pday,
                        "broker": rep.get("broker") or "-",
                        "title": str(rep.get("title") or "")[:120],
                        "direction": rdir or "neutral",
                        "summary": str(trend.get("summary") or "")[:240],
                    })
            else:
                rep_prev30_tot += 1

        matched_signals.sort(key=lambda x: (int(x.get("importance") or 0), str(x.get("date") or "")), reverse=True)
        matched_reports.sort(key=lambda x: str(x.get("date") or ""), reverse=True)

        recent_net = recent_pos - recent_neg
        prev_net = prev_pos - prev_neg
        delta_30d = recent_net - prev_net
        sig_bull_ratio_30d = sig_bull_30 / max(1, sig_bull_30 + sig_bear_30)
        sig_bull_ratio_prev30 = sig_bull_prev30 / max(1, sig_bull_prev30 + sig_bear_prev30)
        rep_bull_ratio_30d = rep_30_bull / max(1, rep_30_tot)
        report_surge = bool(rep_30_tot >= 4 and rep_30_tot >= max(2, rep_prev30_tot) * 1.8 and rep_bull_ratio_30d >= 0.70)

        belief_trend = str(belief.get("trend") or "none")
        belief_rating = str(belief.get("rating") or "none")
        belief_breakthrough = belief_trend in {"reversal_up", "uptrend"} or belief.get("rating_change") == "upgrade"

        # Determine ExpectationRung (L0..L4)
        rung = _derive_expectation_rung(
            f10_summary=f10_summary,
            catalyst_hits=catalyst_hits,
            matched_reports=matched_reports,
            belief_breakthrough=belief_breakthrough,
        )

        rs20 = float(market_metrics.get("rs20") or 0.0)
        has_bad_news = (
            sig_bear_30 >= 15 and sig_bull_ratio_30d <= 0.25
        ) or str(f10_summary.get("f10_role") or "") == "BOTTOM_CLEARANCE_BACKING"
        bad_news_immunity = bool(has_bad_news and rs20 >= 0.0)

        return {
            "expectation_rung": rung.value,
            "belief_rating": belief_rating,
            "belief_trend": belief_trend,
            "belief_summary": str(belief.get("summary") or "")[:260],
            "belief_bull_factors": list(belief.get("bull_factors") or [])[:4],
            "belief_bear_factors": list(belief.get("bear_factors") or [])[:4],
            "belief_breakthrough": belief_breakthrough,
            "recent_30d_pos": round(recent_pos, 2),
            "recent_30d_neg": round(recent_neg, 2),
            "recent_30d_net": round(recent_net, 2),
            "delta_vs_prev_30d": round(delta_30d, 2),
            "signal_bull_count_30d": sig_bull_30,
            "signal_bear_count_30d": sig_bear_30,
            "signal_bull_ratio_30d": round(sig_bull_ratio_30d, 3),
            "signal_bull_ratio_prev30": round(sig_bull_ratio_prev30, 3),
            "report_count_30d": rep_30_tot,
            "report_count_prev30": rep_prev30_tot,
            "report_bull_ratio_30d": round(rep_bull_ratio_30d, 3),
            "report_surge": report_surge,
            "lead_catalyst_types": sorted(catalyst_hits.keys()),
            "lead_catalyst_counts": catalyst_hits,
            "recent_high_signals": matched_signals[:6],
            "recent_reports": matched_reports[:5],
            "bad_news_immunity": bad_news_immunity,
        }


def _signal_matches_track(sig: dict[str, Any], alias_keys: set[str]) -> bool:
    for field in ("industries", "concepts"):
        for val in sig.get(field) or []:
            if str(val or "").strip().casefold() in alias_keys:
                return True
    return False


def _report_matches_track(rep: dict[str, Any], alias_keys: set[str]) -> bool:
    candidates: list[str] = [str(rep.get("industry") or "")]
    for field in ("sub_industries", "concepts"):
        candidates.extend(str(x or "") for x in (rep.get(field) or []))
    return any(c.strip().casefold() in alias_keys for c in candidates if c.strip())


def _derive_expectation_rung(
    *,
    f10_summary: dict[str, Any],
    catalyst_hits: dict[str, int],
    matched_reports: list[dict[str, Any]],
    belief_breakthrough: bool,
) -> ExpectationRung:
    if str(f10_summary.get("f10_role") or "") == "HIGH_REALIZATION_WARNING":
        return ExpectationRung.L4_EARNINGS_REALIZED
    if (
        "订单/排产/CapEx" in catalyst_hits
        or "业绩预告/兑现" in catalyst_hits
        or float(f10_summary.get("positive_forecast_ratio") or 0.0) >= 0.50
    ):
        return ExpectationRung.L3_ORDER_FORECAST
    if (
        "价格/景气底拐点" in catalyst_hits
        or len(matched_reports) >= 1
        or belief_breakthrough
    ):
        return ExpectationRung.L2_CHANNEL_PRICE
    if "供给收缩/出清" in catalyst_hits or "政策/技术奇点" in catalyst_hits:
        return ExpectationRung.L1_NARRATIVE_POLICY
    return ExpectationRung.L0_NONE

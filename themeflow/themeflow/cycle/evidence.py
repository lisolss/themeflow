"""ThemeFlow Cycle V4 P1: expectation evidence layer (E1 news corroboration, E2 persistence, M market).

Design (docs/2026-11-26-cycle-v4-remediation-plan.md, r3 section 4.1):
- E1 events come from 4 physical source families: telegram (tg:*), rss (rss:*), sell-side reports
  (info/reports_parsed, canonical; signals with source=report are dropped to avoid double counting),
  and earnings forecasts (f10/forecast). High-frequency industry data (P2) will be a 5th family.
- Signals are kept only when relevance == 2, importance >= 2 and direction is bullish/bearish, and
  only the four expectation categories count: policy / industry trend / company / earnings.
- Dedup (v2, 2026-11-27): an item joins an existing same-direction event only if the event's first item
  is at most 7 days older (event span is bounded, no chaining) and the item shares with the event's seed
  item either (a) an "anchor" keyword (seen <= dedup_anchor_df90 times market-wide in the trailing
  90 days, i.e. a specific name such as a company / mission / policy) or (b) keyword Jaccard >= 0.5.
  If both summaries contain specific numbers (decimals or >= 3 digits, years excluded) they must share
  at least one, so different companies' monthly sales reports are not merged.
- Every statistic at `as_of` only uses items dated <= as_of (strict PIT), including items that were
  merged into an earlier event.
- "corroborated" = absolute floor AND relative anomaly vs the track's own trailing 13-week baseline.
- "persistent"   = corroborated in >= 2 of the last 3 weekly checkpoints (as_of, -7d, -14d).

Parameters below are frozen after one calibration on weekly trigger counts (never on returns).
"""
from __future__ import annotations

import ast
import bisect
import re
import csv
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

PARAMS: dict[str, Any] = {
    "version": "v4.2-e1-2026-11-27-noise-substance",
    "window_days": 14,
    "min_events": 5,
    "min_high_importance": 2,      # events with importance >= 3
    "min_families": 2,
    "min_categories": 2,
    "min_industry_events": 2,      # V4.2: non-company events (景气/政策/业绩) floor so company chatter alone never triggers
    "dedup_days": 7,
    "dedup_jaccard": 0.5,
    "dedup_anchor_df90": 15,
    "baseline_weeks": 13,
    "min_baseline_weeks": 8,
    "heat_ratio": 1.5,             # last-4w events >= baseline weekly mean * 4 * 1.5
    "share_lift": 0.15,            # 14d weighted bull share - baseline mean share
    "persist_of": (2, 3),          # corroborated in >= 2 of last 3 weekly checkpoints
    "expansion_window_days": 28,
}

BULL_CATEGORY = {
    "policy_positive": "政策",
    "industry_trend": "景气",
    "company_event": "公司",
    "earnings_up": "业绩",
}
BEAR_CATEGORY = {
    "policy_negative": "政策",
    "industry_trend": "景气",
    "company_event": "公司",
    "earnings_down": "业绩",
}
FORECAST_BULL = {"预增": 3, "扭亏": 3, "略增": 2, "续盈": 2}
FORECAST_BEAR = {"预减": 3, "首亏": 3, "增亏": 3, "略减": 2, "续亏": 2}


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_YEAR_RE = re.compile(r"^(19|20)\d\d$")

# V4.2 E1 noise filters: drop corporate governance / PR wrapper chatter and pure tape-recap circularity
_UNIVERSAL_PR_NOISE_RE = re.compile(
    r"(撤销退市风险警示|撤销其他风险警示|摘帽|拟回购|回购股份|注销回购|股权激励|员工持股|"
    r"接入千问|接入deepseek|接入豆包|接入文心|更名为|证券简称变更)",
    re.IGNORECASE,
)
_COMPANY_NOISE_RE = re.compile(
    r"(股东减持|股东增持|实控人增持|大股东增持|股权质押|解除质押|互动易|董秘回复|在互动平台|接入大模型)",
    re.IGNORECASE,
)
_TAPE_RECAP_RE = re.compile(
    r"(掀起涨停潮|涨停潮|跌停潮|概念股拉升|概念股走强|概念股活跃|概念股大涨|板块大涨|板块拉升|"
    r"盘中拉升|尾盘拉升|午后拉升|连板|龙虎榜|游资|股价异动|股票交易异常波动|交易异常波动)"
)
_FUNDAMENTAL_CATALYST_RE = re.compile(
    r"(涨价|提价|调价|报价上调|订单|中标|签约|排产|满产|产能|扩产|去产能|去化|收储|补贴|"
    r"政策|规划|法案|关税|反倾销|降息|降准|业绩|净利|营收|预增|扭亏|毛利率|获批|临床|FDA|集采|"
    r"出货量|销量|装机量|渗透率|突破|量产|供不应求|缺货|景气)",
    re.IGNORECASE,
)


def _nums(text: str) -> frozenset[str]:
    return frozenset(n for n in _NUM_RE.findall(text or "") if ("." in n or len(n) >= 3) and not _YEAR_RE.match(n))


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def _shift(day: str, days: int) -> str:
    return (_d(day) + timedelta(days=days)).isoformat()


def _family(source: str) -> str:
    s = str(source or "").lower()
    if s.startswith("tg") or s.startswith("telegram"):
        return "telegram"
    if s.startswith("rss"):
        return "rss"
    if s.startswith("report") or s.startswith("rpt"):
        return "report"
    return "other"


def _literal(val: Any) -> Any:
    if isinstance(val, (list, dict)):
        return val
    if not isinstance(val, str) or not val.strip():
        return None
    text = val.strip()
    if text[0] in "[{(":
        try:
            return ast.literal_eval(text)
        except (ValueError, SyntaxError):
            try:
                return json.loads(text)
            except ValueError:
                return None
    return text


def _as_list(val: Any) -> list[str]:
    obj = _literal(val)
    if isinstance(obj, (list, tuple)):
        return [str(x).strip() for x in obj if str(x).strip()]
    if isinstance(obj, str):
        return [obj.strip()]
    return []


@dataclass(slots=True)
class _Item:
    day: str
    direction: str          # "bull" | "bear"
    category: str
    family: str
    importance: int
    confidence: int
    weight: float
    keywords: frozenset[str]
    summary: str
    codes: tuple[str, ...] = ()


@dataclass(slots=True)
class _Event:
    day: str                # first item day
    direction: str
    keywords: set[str]      # seed item keywords (not the union: avoids drifting merges)
    last_day: str
    items: list[_Item] = field(default_factory=list)
    nums: set[str] = field(default_factory=set)

    def items_until(self, as_of: str) -> list[_Item]:
        return [it for it in self.items if it.day <= as_of]


class ExpectationEvidence:
    """Read-only builder of PIT expectation evidence per track (E1/E2) over info/ and f10/forecast."""

    def __init__(self, info_root: Path | str | None, f10_root: Path | str | None = None, params: dict[str, Any] | None = None, hf: Any = None) -> None:
        self.info_root = Path(info_root) if info_root else None
        self.f10_root = Path(f10_root) if f10_root else None
        self.hf = hf  # P2: HFIndicators (futures -> family "hf_data"); None disables
        self.p = {**PARAMS, **(params or {})}
        self._sig_by_term: dict[str, list[_Item]] | None = None
        self._rep_items: list[tuple[set[str], set[str], _Item]] | None = None
        self._fc_cache: dict[str, list[_Item]] = {}
        self._events: dict[str, list[_Event]] = {}
        self._ev_by_dir: dict[str, dict[str, list[_Event]]] = {}
        self._event_days: dict[str, dict[str, list[str]]] = {}
        self._belief_hist: dict[str, list[dict[str, Any]] | None] = {}
        self._global_days: dict[str, list[str]] = {"bull": [], "bear": []}
        self._global_sorted = False
        self._kw_days: dict[str, list[str]] = defaultdict(list)
        self._kw_sorted = False
        self.data_start: str | None = None
        self.load_errors: list[str] = []
        self.filtered_noise_counts: dict[str, int] = {"company_noise": 0, "tape_recap": 0}

    # ------------------------------------------------------------------ loading
    def _load_signals(self) -> None:
        if self._sig_by_term is not None:
            return
        by_term: dict[str, list[_Item]] = defaultdict(list)
        self._sig_by_term = by_term
        if not self.info_root:
            return
        sig_dir = self.info_root / "signals"
        if not sig_dir.exists():
            return
        first: str | None = None
        for fp in sorted(sig_dir.glob("*.json")):
            day = fp.stem
            if len(day) != 10:
                continue
            try:
                raw = json.loads(fp.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                self.load_errors.append(f"signals:{day}:{exc}")
                continue
            items = raw.get("signals", raw) if isinstance(raw, dict) else raw
            if not isinstance(items, list):
                continue
            first = first or day
            for it in items:
                if not isinstance(it, dict):
                    continue
                fam = _family(it.get("source"))
                if fam == "report":      # canonical report source is info/reports_parsed
                    continue
                try:
                    rel = int(it.get("relevance") or 0)
                    imp = int(it.get("importance") or 1)
                    conf = int(it.get("confidence") or 1)
                except (TypeError, ValueError):
                    continue
                if rel != 2 or imp < 2:
                    continue
                dirn = str(it.get("signal_direction") or "").lower()
                stype = str(it.get("signal_type") or "")
                if dirn == "bullish" and stype in BULL_CATEGORY:
                    direction, cat = "bull", BULL_CATEGORY[stype]
                elif dirn == "bearish" and stype in BEAR_CATEGORY:
                    direction, cat = "bear", BEAR_CATEGORY[stype]
                else:
                    continue
                raw_summary = str(it.get("summary_cn") or "")
                raw_kws = [str(k).strip() for k in (it.get("keywords") or []) if str(k).strip()]
                noise_text = f"{raw_summary} {' '.join(raw_kws)}"
                if _UNIVERSAL_PR_NOISE_RE.search(noise_text) or (cat == "公司" and _COMPANY_NOISE_RE.search(noise_text)):
                    self.filtered_noise_counts["company_noise"] += 1
                    continue
                if _TAPE_RECAP_RE.search(noise_text) and not _FUNDAMENTAL_CATALYST_RE.search(noise_text):
                    self.filtered_noise_counts["tape_recap"] += 1
                    continue
                kws = frozenset(k.casefold() for k in raw_kws)
                item = _Item(
                    day=day, direction=direction, category=cat, family=fam,
                    importance=imp, confidence=conf, weight=float(imp * conf),
                    keywords=kws, summary=raw_summary[:160],
                )
                self._global_days[direction].append(day)
                for k in kws:
                    self._kw_days[k].append(day)
                terms: set[str] = set()
                for fld in ("industries", "concepts"):
                    for v in it.get(fld) or []:
                        t = str(v or "").strip().casefold()
                        if t:
                            terms.add(t)
                for t in terms:
                    by_term[t].append(item)
        self.data_start = first

    def _load_reports(self) -> None:
        if self._rep_items is not None:
            return
        out: list[tuple[set[str], set[str], _Item]] = []
        self._rep_items = out
        if not self.info_root:
            return
        root = self.info_root / "reports_parsed"
        if not root.exists():
            return
        for sub in sorted(root.iterdir()):
            if not sub.is_dir() or len(sub.name) != 10 or not sub.name[:4].isdigit():
                continue
            day = sub.name
            seen_ids: set[str] = set()
            for fp in sub.glob("*.json"):
                try:
                    doc = json.loads(fp.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    continue
                if not isinstance(doc, dict):
                    continue
                rid = str(doc.get("id") or doc.get("title") or fp.stem)
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
                trend = _literal(doc.get("industry_trend"))
                trend = trend if isinstance(trend, dict) else {}
                dirn = str(trend.get("direction") or "").lower()
                if dirn not in {"bullish", "bearish"}:
                    continue
                try:
                    conf = int(trend.get("confidence") or 2)
                except (TypeError, ValueError):
                    conf = 2
                imp = 3 if conf >= 4 else 2
                rtype = str(doc.get("report_type") or "")
                cat = "公司" if "company" in rtype else "景气"
                terms = {t.casefold() for t in [str(doc.get("industry") or "")] + _as_list(doc.get("sub_industries")) + _as_list(doc.get("concepts")) if t}
                codes: set[str] = set()
                stocks = _literal(doc.get("stocks"))
                if isinstance(stocks, list):
                    for s in stocks:
                        if isinstance(s, dict) and str(s.get("code") or "").strip():
                            codes.add(str(s["code"]).strip().zfill(6))
                kws = frozenset(str(k).strip().casefold() for k in _as_list(doc.get("keywords")))
                item = _Item(
                    day=day, direction="bull" if dirn == "bullish" else "bear", category=cat, family="report",
                    importance=imp, confidence=min(3, max(1, conf - 1)), weight=float(imp * min(3, max(1, conf - 1))),
                    keywords=kws, summary=str(doc.get("title") or "")[:160], codes=tuple(sorted(codes)),
                )
                self._global_days[item.direction].append(day)
                for k in kws:
                    self._kw_days[k].append(day)
                out.append((terms, codes, item))

    def _forecasts(self, code: str) -> list[_Item]:
        if code in self._fc_cache:
            return self._fc_cache[code]
        rows: list[_Item] = []
        if self.f10_root:
            fp = self.f10_root / "forecast" / code / "forecast.csv"
            if fp.exists():
                try:
                    with fp.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
                        for r in csv.DictReader(fh):
                            pub = str(r.get("profitForcastExpPubDate") or "")[:10]
                            typ = str(r.get("profitForcastType") or "").strip()
                            if len(pub) != 10:
                                continue
                            if typ in FORECAST_BULL:
                                imp, dirn = FORECAST_BULL[typ], "bull"
                            elif typ in FORECAST_BEAR:
                                imp, dirn = FORECAST_BEAR[typ], "bear"
                            else:
                                continue
                            rows.append(_Item(
                                day=pub, direction=dirn, category="业绩", family="forecast",
                                importance=imp, confidence=3, weight=float(imp * 3),
                                keywords=frozenset({f"fc:{code}:{str(r.get('profitForcastExpStatDate') or '')[:10]}"}),
                                summary=f"{code} 业绩预告 {typ}", codes=(code,),
                            ))
                except OSError:
                    pass
        self._fc_cache[code] = rows
        return rows

    # ------------------------------------------------------------- event build
    def _build_events(self, name: str, terms: set[str], codes: set[str]) -> list[_Event]:
        if name in self._events:
            return self._events[name]
        self._load_signals()
        self._load_reports()
        items: list[_Item] = []
        seen: set[int] = set()
        for t in terms:
            for it in (self._sig_by_term or {}).get(t, ()):
                if id(it) not in seen:
                    seen.add(id(it))
                    items.append(it)
        for rterms, rcodes, it in self._rep_items or ():
            if (rterms & terms) or (rcodes & codes):
                items.append(it)
        for c in codes:
            items.extend(self._forecasts(c))
        if self.hf is not None:
            for h in self.hf.items_for_track(name):
                imp = int(h.get("importance") or 2)
                items.append(_Item(
                    day=str(h["day"]), direction=str(h["direction"]), category="景气", family="hf_data",
                    importance=imp, confidence=3, weight=float(imp * 3),
                    keywords=frozenset(h.get("keywords") or []), summary=str(h.get("summary") or "")[:160],
                ))
        items.sort(key=lambda x: x.day)

        events: list[_Event] = []
        active: list[_Event] = []
        win = int(self.p["dedup_days"])
        thr = float(self.p["dedup_jaccard"])
        anchor_max = int(self.p.get("dedup_anchor_df90") or 0)
        for it in items:
            cutoff = _shift(it.day, -win)
            active = [e for e in active if e.day >= cutoff]
            target: _Event | None = None
            it_nums = _nums(it.summary)
            if it.keywords:
                best = 0.0
                for e in active:
                    if e.direction != it.direction:
                        continue
                    shared = e.keywords & it.keywords
                    if not shared:
                        continue
                    if it_nums and e.nums and not (it_nums & e.nums):
                        continue
                    anchored = anchor_max > 0 and any(self._kw_df90(k, it.day) <= anchor_max for k in shared)
                    jac = len(shared) / (len(e.keywords | it.keywords) or 1)
                    score = (1.0 + len(shared)) if anchored else (jac if jac >= thr else 0.0)
                    if score > best:
                        best, target = score, e
            if target is None:
                target = _Event(day=it.day, direction=it.direction, keywords=set(it.keywords), last_day=it.day)
                events.append(target)
                active.append(target)
            target.last_day = max(target.last_day, it.day)
            target.nums |= it_nums
            target.items.append(it)
        self._events[name] = events
        self._ev_by_dir[name] = {
            "bull": [e for e in events if e.direction == "bull"],
            "bear": [e for e in events if e.direction == "bear"],
        }
        self._event_days[name] = {
            "bull": [e.day for e in self._ev_by_dir[name]["bull"]],
            "bear": [e.day for e in self._ev_by_dir[name]["bear"]],
        }
        return events

    # ------------------------------------------------------------ statistics
    def _window(self, name: str, direction: str, start_excl: str, end_incl: str) -> list[_Event]:
        days = self._event_days[name][direction]
        lo = bisect.bisect_right(days, start_excl)
        hi = bisect.bisect_right(days, end_incl)
        return self._ev_by_dir[name][direction][lo:hi]

    def _count(self, name: str, direction: str, start_excl: str, end_incl: str) -> int:
        days = self._event_days[name][direction]
        return bisect.bisect_right(days, end_incl) - bisect.bisect_right(days, start_excl)

    def ready_date(self) -> str | None:
        """First date on which E1 has enough baseline (data_start + baseline + 4 weeks)."""
        self._load_signals()
        if not self.data_start:
            return None
        return _shift(self.data_start, 7 * (int(self.p["min_baseline_weeks"]) + 4))

    def _kw_df90(self, kw: str, day: str) -> int:
        """How often `kw` appeared market-wide in (day-90, day] (PIT: nothing after `day`)."""
        if not self._kw_sorted:
            for v in self._kw_days.values():
                v.sort()
            self._kw_sorted = True
        days = self._kw_days.get(kw)
        if not days:
            return 0
        return bisect.bisect_right(days, day) - bisect.bisect_right(days, _shift(day, -90))

    def _gcount(self, direction: str, start_excl: str, end_incl: str) -> int:
        if not self._global_sorted:
            for k in self._global_days:
                self._global_days[k].sort()
            self._global_sorted = True
        days = self._global_days[direction]
        return bisect.bisect_right(days, end_incl) - bisect.bisect_right(days, start_excl)

    def _weighted(self, evs: list[_Event], as_of: str) -> float:
        tot = 0.0
        for e in evs:
            its = e.items_until(as_of)
            if its:
                tot += max(i.weight for i in its)
        return tot

    def _share(self, name: str, start_excl: str, end_incl: str) -> float | None:
        b = self._weighted(self._window(name, "bull", start_excl, end_incl), end_incl)
        s = self._weighted(self._window(name, "bear", start_excl, end_incl), end_incl)
        return (b / (b + s)) if (b + s) > 0 else None

    def _corroboration(self, name: str, as_of: str, direction: str) -> dict[str, Any]:
        p = self.p
        w = int(p["window_days"])
        start = _shift(as_of, -w)
        evs = [e for e in self._window(name, direction, start, as_of) if e.items_until(as_of)]
        fams: set[str] = set()
        cats: set[str] = set()
        hi_imp = 0
        ind_evs = 0
        for e in evs:
            its = e.items_until(as_of)
            fams |= {i.family for i in its}
            e_cats = {i.category for i in its}
            cats |= e_cats
            if e_cats & {"景气", "政策", "业绩"}:
                ind_evs += 1
            if max(i.importance for i in its) >= 3:
                hi_imp += 1
        abs_ok = (
            len(evs) >= int(p["min_events"]) and hi_imp >= int(p["min_high_importance"])
            and len(fams) >= int(p["min_families"]) and len(cats) >= int(p["min_categories"])
            and ind_evs >= int(p.get("min_industry_events", 2))
        )
        # relative anomaly vs own trailing baseline (weekly bins)
        last4 = self._count(name, direction, _shift(as_of, -28), as_of)
        g_last4 = self._gcount(direction, _shift(as_of, -28), as_of)
        base_bins: list[int] = []
        g_bins: list[int] = []
        base_shares: list[float] = []
        ds = self.data_start
        for k in range(4, 4 + int(p["baseline_weeks"])):
            b_end = _shift(as_of, -7 * k)
            b_start = _shift(as_of, -7 * (k + 1))
            if ds and b_start < _shift(ds, -1):
                break
            base_bins.append(self._count(name, direction, b_start, b_end))
            g_bins.append(self._gcount(direction, b_start, b_end))
            sh = self._share(name, b_start, b_end)
            if sh is not None:
                base_shares.append(sh if direction == "bull" else 1.0 - sh)
        rel_ok = False
        base_mean = None
        heat_ratio_obs = None
        if len(base_bins) >= int(p["min_baseline_weeks"]):
            base_mean = sum(base_bins) / len(base_bins)
            # normalise by market-wide item volume so pipeline volume changes do not light every track
            cur_rate = last4 / g_last4 if g_last4 else 0.0
            base_rate = (sum(base_bins) / sum(g_bins)) if sum(g_bins) else 0.0
            if base_rate > 0:
                heat_ratio_obs = cur_rate / base_rate
            heat_ok = last4 >= int(p["min_events"]) and (
                (heat_ratio_obs is not None and heat_ratio_obs >= float(p["heat_ratio"]))
                or base_rate == 0
            )
            cur_share = self._share(name, start, as_of)
            cur_dir_share = None if cur_share is None else (cur_share if direction == "bull" else 1.0 - cur_share)
            lift_ok = bool(
                cur_dir_share is not None and len(base_shares) >= int(p["min_baseline_weeks"])
                and len(evs) >= int(p["min_events"])
                and cur_dir_share - sum(base_shares) / len(base_shares) >= float(p["share_lift"])
            )
            rel_ok = bool(heat_ok or lift_ok)
        return {
            "ok": bool(abs_ok and rel_ok),
            "abs_ok": abs_ok,
            "rel_ok": rel_ok,
            "events": len(evs),
            "industry_events": ind_evs,
            "high_importance": hi_imp,
            "families": sorted(fams),
            "categories": sorted(cats),
            "last4w": last4,
            "baseline_weekly_mean": round(base_mean, 3) if base_mean is not None else None,
            "heat_ratio": round(heat_ratio_obs, 3) if heat_ratio_obs is not None else None,
        }

    def evaluate(
        self,
        *,
        name: str,
        aliases: list[str],
        codes: list[str],
        as_of: str,
    ) -> dict[str, Any]:
        """Return PIT E1 evidence for one track at `as_of` (a trading day, YYYY-MM-DD)."""
        terms = {str(a).strip().casefold() for a in ([name] + list(aliases or [])) if str(a).strip()}
        code_set = {str(c).zfill(6) for c in codes or []}
        self._build_events(name, terms, code_set)
        cur = self._corroboration(name, as_of, "bull")
        prev1 = self._corroboration(name, _shift(as_of, -7), "bull")
        prev2 = self._corroboration(name, _shift(as_of, -14), "bull")
        hits = [cur["ok"], prev1["ok"], prev2["ok"]]
        need, of = self.p["persist_of"]
        neg = self._corroboration(name, as_of, "bear")
        neg_prev = self._corroboration(name, _shift(as_of, -7), "bear")

        exp_start = _shift(as_of, -int(self.p["expansion_window_days"]))
        exp_bull = [e for e in self._window(name, "bull", exp_start, as_of) if e.items_until(as_of)]
        exp_fams: set[str] = set()
        exp_cats: set[str] = set()
        exp_codes: set[str] = set()
        exp_cat_counts: dict[str, int] = defaultdict(int)
        for e in exp_bull:
            e_cats: set[str] = set()
            for i in e.items_until(as_of):
                exp_fams.add(i.family)
                exp_cats.add(i.category)
                e_cats.add(i.category)
                exp_codes |= set(i.codes) & code_set
            for c_nm in e_cats:
                exp_cat_counts[c_nm] += 1
        bull4 = self._count(name, "bull", _shift(as_of, -28), as_of)
        bear4 = self._count(name, "bear", _shift(as_of, -28), as_of)
        share4 = self._share(name, _shift(as_of, -28), as_of)
        # positive events 10~28 days ago (for "good news, no rally")
        lagged_bull = self._count(name, "bull", _shift(as_of, -28), _shift(as_of, -10))
        key_events = []
        for e in sorted(exp_bull + [e for e in self._window(name, "bear", exp_start, as_of) if e.items_until(as_of)],
                        key=lambda x: x.day, reverse=True)[:10]:
            its = e.items_until(as_of)
            top = max(its, key=lambda i: (i.importance, i.confidence))
            key_events.append({
                "date": e.day, "direction": e.direction, "category": top.category,
                "families": sorted({i.family for i in its}), "importance": top.importance,
                "merged": len(its), "summary": top.summary,
            })
        heat_hist = [self._count(name, "bull", _shift(as_of, -7 * k - 28), _shift(as_of, -7 * k))
                     + self._count(name, "bear", _shift(as_of, -7 * k - 28), _shift(as_of, -7 * k))
                     for k in range(1, 53)
                     if not self.data_start or _shift(as_of, -7 * k - 28) >= _shift(self.data_start, -1)]
        heat_now = bull4 + bear4
        heat_pct = None
        if len(heat_hist) >= 26:
            heat_pct = sum(1 for h in heat_hist if h <= heat_now) / len(heat_hist)
        return {
            "params_version": self.p["version"],
            "data_start": self.data_start,
            "has_data": bool(self.data_start and as_of >= self.data_start),
            "corroborated": cur["ok"],
            "persistent": sum(1 for h in hits if h) >= int(need),
            "corroborated_hist": hits,
            "neg_corroborated": neg["ok"],
            "neg_corroborated_2w": bool(neg["ok"] and neg_prev["ok"]),
            "bull": cur,
            "bear": neg,
            "expansion": {"families": sorted(exp_fams), "categories": sorted(exp_cats), "companies": sorted(exp_codes)},
            "bull_cat_counts_28d": dict(exp_cat_counts),
            "bull_4w": bull4,
            "bear_4w": bear4,
            "bull_share_4w": round(share4, 4) if share4 is not None else None,
            "lagged_bull_10_28d": lagged_bull,
            "heat_4w": heat_now,
            "heat_own_pct": round(heat_pct, 4) if heat_pct is not None else None,
            "heat_below_baseline": bool(
                cur["baseline_weekly_mean"] is not None and bull4 < cur["baseline_weekly_mean"] * 4.0
            ),
            "key_events": key_events,
        }

    # ------------------------------------------------------------------- E2
    def belief_persistent(self, aliases: list[str], as_of: str) -> dict[str, Any]:
        hist = None
        for a in aliases:
            key = str(a)
            if key not in self._belief_hist:
                self._belief_hist[key] = self._read_belief_history(key)
            if self._belief_hist[key]:
                hist = self._belief_hist[key]
                break
        if not hist:
            return {"persistent": False, "weeks_up": 0, "has_data": False}
        vis = [h for h in hist if str(h.get("update_date") or "")[:10] <= as_of]
        if not vis:
            return {"persistent": False, "weeks_up": 0, "has_data": False}
        d0 = _d(as_of)
        weeks_up = 0
        for k in range(3):
            iso = (d0 - timedelta(days=7 * k)).isocalendar()
            wk = [h for h in vis if _d(str(h.get("update_date"))[:10]).isocalendar()[:2] == iso[:2]]
            if wk and str(wk[-1].get("trend") or "") in {"uptrend", "reversal_up"}:
                weeks_up += 1
        last_down = str(vis[-1].get("rating_change") or "") == "downgrade"
        return {"persistent": weeks_up >= 2 and not last_down, "weeks_up": weeks_up, "has_data": True,
                "last_trend": vis[-1].get("trend"), "last_rating": vis[-1].get("rating")}

    def _read_belief_history(self, sector: str) -> list[dict[str, Any]] | None:
        if not self.info_root:
            return None
        fp = self.info_root / "belief" / "history" / f"{sector}.jsonl"
        if not fp.exists():
            return None
        rows: list[dict[str, Any]] = []
        try:
            for line in fp.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("update_date"):
                    rows.append(obj)
        except OSError:
            return None
        rows.sort(key=lambda r: str(r.get("update_date")))
        return rows


def derive_unified_rung(
    e1: dict[str, Any] | None,
    f10: dict[str, Any] | None,
    *,
    belief_persistent: bool = False,
    hf_up: bool = False,
) -> str:
    """V4.2 unified expectation rung derived strictly from clean deduplicated E1 + F10 + HF data.

    Replaces the split-brain leading_info.py regex scan (which scanned relevance>=1 un-deduplicated signals)
    so expectation_rung, E1 corroboration, and overheat '业绩已明牌' share one coherent evidence base.
    """
    e1 = e1 or {}
    f10 = f10 or {}
    exp = e1.get("expansion") or {}
    exp_fams = set(exp.get("families") or [])
    exp_cats = set(exp.get("categories") or [])
    cat_cnts = e1.get("bull_cat_counts_28d") or {}

    def _f(v: Any) -> float | None:
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    agg_yoy = _f(f10.get("agg_np_yoy"))
    med_yoy = _f(f10.get("median_np_yoy"))
    ld_yoy = _f(f10.get("leader_median_np_yoy"))
    pdiff = _f(f10.get("profit_diff"))
    f10_role = str(f10.get("f10_role") or "")
    fc_cnt = int(f10.get("forecast_count") or 0)
    pos_fc = _f(f10.get("positive_forecast_ratio"))
    agg_rev = _f(f10.get("agg_rev_yoy"))
    agg_gm = _f(f10.get("agg_gm_change")) if f10.get("gm_applicable", True) else None

    # L4: Realized quarterly earnings already printed in F10
    if (
        f10_role == "HIGH_REALIZATION_WARNING"
        or (agg_yoy is not None and agg_yoy >= 0.25)
        or (med_yoy is not None and med_yoy >= 0.25)
        or (ld_yoy is not None and ld_yoy >= 0.35 and (agg_yoy is None or agg_yoy >= 0.10))
        or (pdiff is not None and pdiff >= 0.70)
    ):
        return "L4_earnings_realized"

    # L3: Earnings forecasts / order visibility verified by clean E1 earnings events or F10 forecasts
    earnings_ev = int(cat_cnts.get("业绩") or 0)
    if (
        earnings_ev >= 2
        or (fc_cnt >= 2 and pos_fc is not None and pos_fc >= 0.60)
        or (
            bool(e1.get("corroborated"))
            and f10_role == "EARLY_STABILIZING"
            and ((agg_rev is not None and agg_rev >= 0.10) or (agg_gm is not None and agg_gm > 0.0))
        )
    ):
        return "L3_order_forecast"

    # L2: High-frequency price / channel / industry trend corroboration
    trend_ev = int(cat_cnts.get("景气") or 0)
    if (
        hf_up
        or "hf_data" in exp_fams
        or trend_ev >= 2
        or (bool(e1.get("corroborated")) and belief_persistent)
    ):
        return "L2_channel_price"

    # L1: Early narrative / policy catalyst
    if (
        bool(e1.get("corroborated"))
        or int(e1.get("bull_4w") or 0) >= 2
        or "政策" in exp_cats
        or belief_persistent
    ):
        return "L1_narrative_policy"

    return "L0_none"


def market_acceptance(market: dict[str, Any], e1: dict[str, Any] | None) -> str:
    """M layer: 'accept' | 'neutral' | 'reject' (r3 4.1)."""
    rs60 = market.get("rs60_vs_lead")
    rs20 = market.get("rs20_vs_lead")
    rs60 = float(rs60) if rs60 is not None else None
    rs20 = float(rs20) if rs20 is not None else None
    good_news_no_rally = bool(e1 and int(e1.get("lagged_bull_10_28d") or 0) >= 2 and rs20 is not None and rs20 < -0.03)
    if (rs60 is not None and rs60 < -0.08) or good_news_no_rally:
        return "reject"
    if (rs60 is not None and rs60 > 0.0) or (rs20 is not None and rs20 > 0.02):
        return "accept"
    return "neutral"

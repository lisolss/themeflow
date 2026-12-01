from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.market.benchmark import benchmark_status_from_market_root, resolve_benchmark_status
from themeflow.market.capital import realtime_capital_scores
from themeflow.market.qeyes_reader import QeyesReader
from themeflow.market.quality import MarketDataManifest
from themeflow.market.sector_map import SectorMap
from themeflow.schemas import Evidence, Theme, ThemeState


class MarketEvidenceBuilder:
    def __init__(
        self,
        market_root: Path | str,
        benchmark_code: str = "000001",
        lookback: int = 5,
        leader_limit: int = 5,
        max_pool_size: int = 300,
        min_leader_rs: float = 0.03,
        min_breadth: float = 0.5,
        benchmark_candidates: list[str] | None = None,
        benchmark_min_rows: int = 2,
        intraday_quotes: list[dict[str, Any]] | None = None,
        min_intraday_change_pct: float = 0.03,
        min_intraday_amount_ratio: float = 2.0,
        min_intraday_breadth: float = 0.5,
        event_reaction_window: int = 3,
        pre_runup_window: int = 3,
        min_event_reaction_rs: float = 0.03,
        min_event_breadth: float = 0.5,
        dormancy_days_min: int = 30,
        chip_cooling_min: float = 0.5,
    ) -> None:
        self.market_root = Path(market_root)
        self.benchmark_code = benchmark_code
        self.lookback = lookback
        self.leader_limit = leader_limit
        self.max_pool_size = max_pool_size
        self.min_leader_rs = min_leader_rs
        self.min_breadth = min_breadth
        self.intraday_quotes = list(intraday_quotes or [])
        self.min_intraday_change_pct = min_intraday_change_pct
        self.min_intraday_amount_ratio = min_intraday_amount_ratio
        self.min_intraday_breadth = min_intraday_breadth
        self.event_reaction_window = event_reaction_window
        self.pre_runup_window = pre_runup_window
        self.min_event_reaction_rs = min_event_reaction_rs
        self.min_event_breadth = min_event_breadth
        self.dormancy_days_min = dormancy_days_min
        self.chip_cooling_min = chip_cooling_min
        self.reader = QeyesReader(self.market_root)
        self.sector_map = SectorMap.from_market_root(self.market_root)
        self.manifest = MarketDataManifest.from_market_root(self.market_root)
        self._bars_cache: dict[str, list[dict[str, Any]]] = {}
        self.benchmark_status = resolve_benchmark_status(self.market_root, benchmark_candidates or [benchmark_code], min_rows=benchmark_min_rows)
        self.benchmark_code = str(self.benchmark_status.get("code") or benchmark_code)

    def build_for_summary_item(self, theme: Theme, item: dict[str, Any], catalyst_count: int) -> list[Evidence]:
        candidates = self._candidate_codes(theme, item)
        scored = self._score_candidates(candidates)
        event_reaction = self._event_reaction(candidates, item)
        leaders = [
            row["code"]
            for row in scored
            if row["rs"] >= self.min_leader_rs and row["return"] > row["benchmark_return"]
        ][: self.leader_limit]
        event_leaders = list(event_reaction.get("leaders") or [])
        theme.core_pool = candidates
        theme.leader_pool = _unique_codes(list(leaders) + event_leaders)[: self.leader_limit]
        now = datetime.now(timezone.utc)
        evidence: list[Evidence] = []
        target = ThemeState.RESURRECTION if theme.state is ThemeState.DORMANT else ThemeState.IGNITION
        if catalyst_count >= 2 or (theme.state is ThemeState.DORMANT and catalyst_count >= 1):
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_news",
                theme.theme_id,
                now,
                "news",
                "catalyst density confirms the theme is active",
                {"count": catalyst_count},
                supports_state=target,
            ))
        if not self.benchmark_status["ok"]:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_benchmark_invalid",
                theme.theme_id,
                now,
                "benchmark_invalid",
                "benchmark data is unavailable or stale; market evidence is disabled",
                self.benchmark_status,
                opposes_state=target,
            ))
        if leaders:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_leader",
                theme.theme_id,
                now,
                "leader",
                "leader pool selected by recent relative strength",
                {"leaders": leaders, "scores": scored[: self.leader_limit]},
                supports_state=target,
            ))
        if event_leaders:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_event_leader",
                theme.theme_id,
                now,
                "leader",
                "leader pool selected by event-anchored reaction",
                {"leaders": event_leaders, "scores": event_reaction.get("scores", [])[: self.leader_limit], "event_anchored": True},
                supports_state=target,
            ))
        if scored and scored[0]["rs"] >= self.min_leader_rs:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_rs",
                theme.theme_id,
                now,
                "relative_strength",
                "best candidate outperformed benchmark over the lookback window",
                {"best_rs": scored[0]["rs"], "best_code": scored[0]["code"]},
                supports_state=target,
            ))
        if event_reaction.get("confirmed"):
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_event_reaction",
                theme.theme_id,
                now,
                "event_reaction",
                "event-anchored price reaction confirmed after the catalyst",
                event_reaction,
                supports_state=target,
            ))
        breadth = self._breadth(scored)
        if scored and breadth >= self.min_breadth:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_breadth",
                theme.theme_id,
                now,
                "breadth",
                "theme pool showed broad benchmark-relative confirmation",
                {"breadth": breadth, "sample_size": len(scored)},
                supports_state=target,
            ))
        if event_reaction.get("confirmed") and float(event_reaction.get("breadth") or 0.0) >= self.min_event_breadth:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_breadth_delta",
                theme.theme_id,
                now,
                "breadth_delta",
                "event-anchored reaction is broad enough across the theme pool",
                {
                    "breadth": event_reaction.get("breadth", 0.0),
                    "sample_size": event_reaction.get("sample_size", 0),
                    "confirmed_count": event_reaction.get("confirmed_count", 0),
                    "event_time": event_reaction.get("event_time", ""),
                },
                supports_state=target,
            ))
        evidence.extend(self._intraday_capital_evidence(theme, candidates, target, now))
        if theme.state is ThemeState.DORMANT and theme.dormancy_days >= self.dormancy_days_min:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_history",
                theme.theme_id,
                now,
                "history",
                "dormant theme has cooled long enough for a resurrection setup",
                {"dormancy_days": theme.dormancy_days},
                supports_state=ThemeState.RESURRECTION,
            ))
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_competition",
                theme.theme_id,
                now,
                "competition",
                "attention release requires separate market attention confirmation",
                {},
                supports_state=ThemeState.RESURRECTION,
            ))
            chip = self._chip_cooling(theme, item, candidates)
            if chip["chip_cooling_score"] >= self.chip_cooling_min:
                evidence.append(Evidence(
                    f"ev_{theme.theme_id}_chip_cooling",
                    theme.theme_id,
                    now,
                    "chip_cooling",
                    "theme has cooled enough for a second-wave setup",
                    chip,
                    supports_state=ThemeState.RESURRECTION,
                ))
        if theme.state is ThemeState.DORMANT and catalyst_count >= 1 and not event_reaction.get("confirmed") and not theme.leader_pool:
            weak = {
                "event_time": event_reaction.get("event_time", _latest_event_time(item)),
                "avg_abnormal_return": event_reaction.get("avg_abnormal_return", 0.0),
                "breadth": event_reaction.get("breadth", 0.0),
                "sample_size": event_reaction.get("sample_size", len(candidates)),
            }
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_fake_news",
                theme.theme_id,
                now,
                "news",
                "old catalyst was mentioned again but price reaction is weak",
                {"count": catalyst_count, "event_time": weak["event_time"]},
                supports_state=ThemeState.FAKE_REBOUND,
            ))
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_weak_price",
                theme.theme_id,
                now,
                "weak_price",
                "event-anchored reaction failed to confirm the old catalyst",
                weak,
                supports_state=ThemeState.FAKE_REBOUND,
            ))
        evidence.extend(
            self._lifecycle_progression_evidence(
                theme=theme,
                scored=scored,
                leaders=leaders,
                event_leaders=event_leaders,
                breadth=breadth,
                event_reaction=event_reaction,
                now=now,
            )
        )
        return evidence

    def _lifecycle_progression_evidence(
        self,
        *,
        theme: Theme,
        scored: list[dict[str, Any]],
        leaders: list[str],
        event_leaders: list[str],
        breadth: float,
        event_reaction: dict[str, Any],
        now: datetime,
    ) -> list[Evidence]:
        if not self.benchmark_status["ok"] or not scored:
            return []
        raw_breadth = self._raw_breadth(scored)
        positive_ratio = sum(1 for row in scored if row["rs"] > 0 and row["return"] > row["benchmark_return"]) / len(scored)
        best_rs = float(scored[0]["rs"])
        core = self._core_pool_stats(scored)
        result: list[Evidence] = []
        if theme.state in {ThemeState.IGNITION, ThemeState.RESURRECTION}:
            if leaders and best_rs >= max(self.min_leader_rs * 1.5, 0.05) and breadth >= self.min_breadth:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_main_wave",
                    theme.theme_id,
                    now,
                    "main_wave_continuation",
                    "leaders and breadth confirm continuation into main wave",
                    {"best_rs": best_rs, "breadth": breadth, "leaders": leaders},
                    supports_state=ThemeState.MAIN_WAVE,
                ))
            elif leaders and len(scored) >= 5 and raw_breadth < 0.15 and positive_ratio < 0.30:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_divergence",
                    theme.theme_id,
                    now,
                    "divergence",
                    "leader strength persists while broad sector participation diverges",
                    {"best_rs": best_rs, "raw_breadth": raw_breadth, "positive_ratio": positive_ratio},
                    supports_state=ThemeState.DIVERGENCE,
                ))
            elif not leaders and not event_leaders and best_rs <= 0.0 and breadth < 0.20:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_fading",
                    theme.theme_id,
                    now,
                    "leader_breakdown",
                    "leaders and breadth failed after ignition",
                    {"best_rs": best_rs, "breadth": breadth},
                    supports_state=ThemeState.FADING,
                ))
        elif theme.state in {ThemeState.MAIN_WAVE, ThemeState.ACCELERATION}:
            max_pre_runup = float(event_reaction.get("max_pre_runup") or 0.0)
            if max_pre_runup >= 0.20 or best_rs >= 0.18:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_crowding",
                    theme.theme_id,
                    now,
                    "crowding",
                    "short-term runup reached crowded threshold",
                    {"best_rs": best_rs, "max_pre_runup": max_pre_runup},
                    supports_state=ThemeState.CROWDED,
                ))
            elif leaders and len(scored) >= 5 and raw_breadth < 0.15 and positive_ratio < 0.30:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_divergence",
                    theme.theme_id,
                    now,
                    "divergence",
                    "main wave breadth diverging from leaders",
                    {"best_rs": best_rs, "raw_breadth": raw_breadth, "positive_ratio": positive_ratio},
                    supports_state=ThemeState.DIVERGENCE,
                ))
            elif not leaders and best_rs <= 0.0:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_fading",
                    theme.theme_id,
                    now,
                    "leader_breakdown",
                    "main wave leaders broke down",
                    {"best_rs": best_rs, "breadth": breadth},
                    supports_state=ThemeState.FADING,
                ))
        elif theme.state is ThemeState.CROWDED:
            if not leaders and best_rs <= 0.0:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_fading",
                    theme.theme_id,
                    now,
                    "leader_breakdown",
                    "crowded theme broke down into fading",
                    {"best_rs": best_rs, "breadth": breadth},
                    supports_state=ThemeState.FADING,
                ))
            elif raw_breadth < 0.25 and positive_ratio < 0.40:
                result.append(Evidence(
                    f"ev_{theme.theme_id}_divergence",
                    theme.theme_id,
                    now,
                    "divergence",
                    "crowded theme entered high-level divergence",
                    {"best_rs": best_rs, "raw_breadth": raw_breadth},
                    supports_state=ThemeState.DIVERGENCE,
                ))
        elif theme.state is ThemeState.DIVERGENCE:
            if (not leaders and best_rs <= 0.0) or (
                len(scored) > 15
                and core["core_strong"] <= 0.10
                and core["core_positive"] <= 0.30
                and core["core_median_rs"] <= -0.02
            ):
                result.append(Evidence(
                    f"ev_{theme.theme_id}_fading",
                    theme.theme_id,
                    now,
                    "leader_breakdown",
                    "divergent theme leaders lost structure",
                    {
                        "best_rs": best_rs,
                        "core_strong": round(core["core_strong"], 4),
                        "core_positive": round(core["core_positive"], 4),
                        "core_median_rs": round(core["core_median_rs"], 4),
                        "breakdown": True,
                    },
                    supports_state=ThemeState.FADING,
                ))
        elif theme.state in {ThemeState.FADING, ThemeState.FAKE_REBOUND}:
            if (not leaders and not event_leaders and breadth < self.min_breadth * 0.5) or (
                len(scored) > 15
                and not event_leaders
                and core["core_strong"] <= 0.05
                and core["core_positive"] <= 0.25
                and core["core_median_rs"] <= -0.03
            ):
                result.append(Evidence(
                    f"ev_{theme.theme_id}_dormant_cooling",
                    theme.theme_id,
                    now,
                    "cooling",
                    "theme has cooled into dormancy",
                    {
                        "breadth": breadth,
                        "best_rs": best_rs,
                        "core_strong": round(core["core_strong"], 4),
                        "core_positive": round(core["core_positive"], 4),
                        "core_median_rs": round(core["core_median_rs"], 4),
                    },
                    supports_state=ThemeState.DORMANT,
                ))
        return result

    def _intraday_capital_evidence(self, theme: Theme, candidates: list[str], target: ThemeState, now: datetime) -> list[Evidence]:
        if not self.intraday_quotes or not candidates:
            return []
        avg_amount_by_code = {code: self._avg_amount(code) for code in candidates}
        scored = realtime_capital_scores(
            candidates,
            self.intraday_quotes,
            avg_amount_by_code,
            min_change_pct=self.min_intraday_change_pct,
            min_amount_ratio=self.min_intraday_amount_ratio,
        )
        confirmed = [row for row in scored if row.get("confirmed")]
        if not confirmed:
            return []
        leaders = [str(row["code"]) for row in confirmed[: self.leader_limit]]
        theme.leader_pool = _unique_codes(list(theme.leader_pool) + leaders)
        breadth = len(confirmed) / max(1, len(scored))
        capital_intensity = sum(float(row.get("capital_score") or 0.0) for row in confirmed) / len(confirmed)
        positive_count = sum(1 for row in scored if float(row.get("change_pct") or 0.0) > 0)
        avg_change_pct = sum(float(row.get("change_pct") or 0.0) for row in scored) / max(1, len(scored))
        quote_coverage = len(scored) / max(1, len(candidates))
        capital_payload = {
            "leaders": leaders,
            "scores": confirmed[: self.leader_limit],
            "breadth": breadth,
            "capital_intensity": capital_intensity,
            "sample_size": len(scored),
            "confirmed_count": len(confirmed),
            "positive_count": positive_count,
            "positive_ratio": positive_count / max(1, len(scored)),
            "avg_change_pct": avg_change_pct,
            "quote_coverage": quote_coverage,
        }
        evidence = [
            Evidence(
                f"ev_{theme.theme_id}_intraday_capital",
                theme.theme_id,
                now,
                "intraday_capital",
                "intraday price and amount expansion confirms capital is entering the theme",
                capital_payload,
                supports_state=target,
            ),
            Evidence(
                f"ev_{theme.theme_id}_intraday_leader",
                theme.theme_id,
                now,
                "leader",
                "leader pool confirmed by intraday capital expansion",
                {"leaders": leaders, "scores": confirmed[: self.leader_limit], "intraday": True},
                supports_state=target,
            ),
            Evidence(
                f"ev_{theme.theme_id}_intraday_rs",
                theme.theme_id,
                now,
                "relative_strength",
                "best intraday leader is outperforming with capital expansion",
                {"best_rs": float(confirmed[0].get("change_pct") or 0.0), "best_code": confirmed[0]["code"], "intraday": True},
                supports_state=target,
            ),
        ]
        if breadth >= self.min_intraday_breadth:
            evidence.append(Evidence(
                f"ev_{theme.theme_id}_intraday_breadth",
                theme.theme_id,
                now,
                "breadth",
                "intraday capital confirmation is broad enough across the theme pool",
                {"breadth": breadth, "sample_size": len(scored), "intraday": True},
                supports_state=target,
            ))
        return evidence

    def _candidate_codes(self, theme: Theme, item: dict[str, Any]) -> list[str]:
        explicit_leaders = [str(code) for code in (item.get("leader_pool") or theme.leader_pool)]
        exact_theme_codes = self.sector_map.codes_for(theme.name)
        codes: list[str] = list(explicit_leaders)
        if exact_theme_codes:
            codes.extend(exact_theme_codes)
        else:
            for name in list(item.get("concepts") or []) + list(item.get("industries") or []):
                codes.extend(self.sector_map.codes_for(str(name)))
        unique = _unique_codes(code for code in codes if code != self.benchmark_code)
        tradable = [code for code in unique if self.manifest.is_tradable_for_evidence(code)]
        return tradable[: self.max_pool_size]

    def _score_candidates(self, candidates: list[str]) -> list[dict[str, Any]]:
        if not self.benchmark_status["ok"]:
            return []
        benchmark_rows = self._recent_bars(self.benchmark_code)
        benchmark_return = _period_return(benchmark_rows)
        scored: list[dict[str, Any]] = []
        for code in candidates:
            if not self.manifest.is_tradable_for_evidence(code):
                continue
            rows = self._recent_bars(code)
            if len(rows) < 2:
                continue
            ret = _period_return(rows)
            rs = ret - benchmark_return
            scored.append({
                "code": code,
                "return": ret,
                "benchmark_return": benchmark_return,
                "rs": rs,
                "amount": float(rows[-1].get("amount") or 0.0),
            })
        scored.sort(key=lambda item: (float(item["rs"]), float(item["amount"])), reverse=True)
        return scored

    def _event_reaction(self, candidates: list[str], item: dict[str, Any]) -> dict[str, Any]:
        event_time = _latest_event_time(item)
        event_date = _date_part(event_time)
        if not event_date or not candidates or not self.benchmark_status["ok"]:
            return {}
        ext_bench = self._event_bars(self.benchmark_code)
        first_ext_date = str((ext_bench[0].get("date") or ext_bench[0].get("datetime") or "") if ext_bench else "")[:10]
        use_extended = bool(first_ext_date and event_date >= first_ext_date)
        benchmark_rows = ext_bench if use_extended else self._recent_bars(self.benchmark_code)
        scores: list[dict[str, Any]] = []
        for code in candidates:
            rows = self._event_bars(code) if use_extended else self._recent_bars(code)
            window = _event_window(rows, event_date, self.event_reaction_window, self.pre_runup_window)
            if not window:
                continue
            benchmark_return = _return_between_dates(benchmark_rows, window["start_date"], window["end_date"])
            event_return = window["post_return"]
            abnormal = event_return - benchmark_return
            confirmed = abnormal >= self.min_event_reaction_rs and event_return > benchmark_return
            scores.append({
                "code": code,
                "event_time": event_time,
                "event_date": event_date,
                "start_date": window["start_date"],
                "end_date": window["end_date"],
                "return": event_return,
                "event_return": event_return,
                "benchmark_return": benchmark_return,
                "rs": abnormal,
                "abnormal_return": abnormal,
                "pre_runup": window["pre_runup"],
                "amount": window["amount"],
                "confirmed": confirmed,
            })
        if not scores:
            return {"event_time": event_time, "event_date": event_date, "scores": [], "confirmed": False, "sample_size": 0}
        scores.sort(key=lambda row: (bool(row["confirmed"]), float(row["abnormal_return"]), float(row["amount"])), reverse=True)
        confirmed_rows = [row for row in scores if row["confirmed"]]
        full_breadth = len(confirmed_rows) / len(scores)
        breadth = full_breadth
        if len(scores) > 15:
            core_pool = sorted(scores, key=lambda row: float(row.get("amount") or 0.0), reverse=True)[: min(20, len(scores))]
            core_strong = sum(1 for row in core_pool if row["confirmed"]) / len(core_pool)
            core_positive = sum(
                1
                for row in core_pool
                if float(row.get("abnormal_return") or 0.0) > 0 and float(row.get("event_return") or 0.0) > float(row.get("benchmark_return") or 0.0)
            ) / len(core_pool)
            if core_strong >= 0.30 and core_positive >= 0.50:
                breadth = max(full_breadth, core_strong, (core_strong + core_positive) / 2.0)
            else:
                breadth = max(full_breadth, core_strong)
        return {
            "event_time": event_time,
            "event_date": event_date,
            "window_days": self.event_reaction_window,
            "pre_runup_window_days": self.pre_runup_window,
            "leaders": [row["code"] for row in confirmed_rows[: self.leader_limit]],
            "scores": scores[: max(self.leader_limit, 10)],
            "confirmed": bool(confirmed_rows),
            "confirmed_count": len(confirmed_rows),
            "sample_size": len(scores),
            "breadth": breadth,
            "raw_breadth": full_breadth,
            "avg_abnormal_return": sum(float(row["abnormal_return"]) for row in confirmed_rows) / len(confirmed_rows) if confirmed_rows else 0.0,
            "max_pre_runup": max(float(row["pre_runup"]) for row in scores),
        }

    def _all_cached_bars(self, code: str) -> list[dict[str, Any]]:
        if code not in self._bars_cache:
            rows = self.reader.daily_bars(code)
            cache_window = max(self.lookback, self.event_reaction_window + self.pre_runup_window + 10, 20)
            self._bars_cache[code] = rows[-cache_window:] if self.lookback > 0 else rows
        return self._bars_cache[code]

    def _event_bars(self, code: str) -> list[dict[str, Any]]:
        rows = self._all_cached_bars(code)
        event_window = max(self.lookback, self.event_reaction_window + self.pre_runup_window + 6, 15)
        return rows[-event_window:] if self.lookback > 0 else rows

    def _recent_bars(self, code: str) -> list[dict[str, Any]]:
        rows = self._all_cached_bars(code)
        return rows[-self.lookback :] if self.lookback > 0 else rows

    def _avg_amount(self, code: str) -> float:
        rows = self._recent_bars(code)
        values = [float(row.get("amount") or 0.0) for row in rows if float(row.get("amount") or 0.0) > 0]
        return sum(values) / len(values) if values else 0.0

    def _chip_cooling(self, theme: Theme, item: dict[str, Any], candidates: list[str]) -> dict[str, Any]:
        profile = item.get("resurrection_profile") if isinstance(item.get("resurrection_profile"), dict) else {}
        profile_score = _safe_float(profile.get("chip_cooling_score"))
        time_score = min(1.0, max(0, int(theme.dormancy_days or 0)) / 90.0)
        drawdown_score = self._pool_drawdown(candidates)
        score = max(profile_score, time_score * 0.70 + drawdown_score * 0.30)
        return {
            "chip_cooling_score": round(max(0.0, min(1.0, score)), 4),
            "dormancy_days": theme.dormancy_days,
            "time_cooling_score": round(time_score, 4),
            "leader_drawdown_score": round(drawdown_score, 4),
            "profile_score": round(profile_score, 4),
        }

    def _pool_drawdown(self, candidates: list[str]) -> float:
        values: list[float] = []
        for code in candidates[: self.leader_limit]:
            rows = self._recent_bars(code)
            closes = [float(row.get("close") or 0.0) for row in rows if float(row.get("close") or 0.0) > 0]
            if len(closes) < 2:
                continue
            peak = max(closes)
            latest = closes[-1]
            if peak > 0:
                values.append(max(0.0, min(1.0, 1.0 - latest / peak)))
        return sum(values) / len(values) if values else 0.0

    def _core_pool_stats(self, scored: list[dict[str, Any]]) -> dict[str, float]:
        if not scored:
            return {"size": 0.0, "core_strong": 0.0, "core_positive": 0.0, "core_median_rs": 0.0}
        core_pool = (
            sorted(scored, key=lambda row: float(row.get("amount") or 0.0), reverse=True)[: min(20, len(scored))]
            if len(scored) > 15
            else scored
        )
        n = len(core_pool)
        core_strong = sum(1 for row in core_pool if row["rs"] >= self.min_leader_rs and row["return"] > row["benchmark_return"]) / n
        core_positive = sum(1 for row in core_pool if row["rs"] > 0 and row["return"] > row["benchmark_return"]) / n
        rs_sorted = sorted(float(row["rs"]) for row in core_pool)
        core_median_rs = rs_sorted[n // 2]
        return {
            "size": float(n),
            "core_strong": core_strong,
            "core_positive": core_positive,
            "core_median_rs": core_median_rs,
        }

    def _raw_breadth(self, scored: list[dict[str, Any]]) -> float:
        if not scored:
            return 0.0
        confirmed = sum(1 for row in scored if row["rs"] >= self.min_leader_rs and row["return"] > row["benchmark_return"])
        return confirmed / len(scored)

    def _breadth(self, scored: list[dict[str, Any]]) -> float:
        if not scored:
            return 0.0
        full_breadth = self._raw_breadth(scored)
        if len(scored) <= 15:
            return full_breadth
        core = self._core_pool_stats(scored)
        core_strong = core["core_strong"]
        core_positive = core["core_positive"]
        if core_strong >= 0.30 and core_positive >= 0.50:
            return max(full_breadth, core_strong, (core_strong + core_positive) / 2.0)
        return max(full_breadth, core_strong)


def _period_return(rows: list[dict[str, Any]]) -> float:
    if len(rows) < 2:
        return 0.0
    start = float(rows[0].get("close") or 0.0)
    end = float(rows[-1].get("close") or 0.0)
    if start == 0:
        return 0.0
    return end / start - 1.0


def _latest_event_time(item: dict[str, Any]) -> str:
    values = list(item.get("event_times") or [])
    return str(values[-1] if values else "")


def _date_part(value: str) -> str:
    text = str(value or "").strip()
    if len(text) >= 10:
        candidate = text[:10]
        try:
            datetime.strptime(candidate, "%Y-%m-%d")
            return candidate
        except ValueError:
            return ""
    return ""


def _event_window(rows: list[dict[str, Any]], event_date: str, post_window: int, pre_window: int) -> dict[str, Any]:
    if len(rows) < 2:
        return {}
    event_index = _first_index_on_or_after(rows, event_date)
    if event_index is None:
        return {}
    start_index = max(0, event_index - 1)
    end_index = min(len(rows) - 1, event_index + max(1, post_window))
    if end_index <= start_index:
        return {}
    pre_index = max(0, start_index - max(1, pre_window))
    start = _safe_float(rows[start_index].get("close"))
    end = _safe_float(rows[end_index].get("close"))
    pre_start = _safe_float(rows[pre_index].get("close"))
    if start <= 0 or end <= 0:
        return {}
    return {
        "start_date": str(rows[start_index].get("date") or "")[:10],
        "end_date": str(rows[end_index].get("date") or "")[:10],
        "post_return": end / start - 1.0,
        "pre_runup": start / pre_start - 1.0 if pre_start > 0 and pre_index < start_index else 0.0,
        "amount": _safe_float(rows[end_index].get("amount")),
    }


def _first_index_on_or_after(rows: list[dict[str, Any]], target_date: str) -> int | None:
    if not rows:
        return None
    first_date = str(rows[0].get("date") or rows[0].get("datetime") or "")[:10]
    if first_date and target_date < first_date:
        return None
    for index, row in enumerate(rows):
        date = str(row.get("date") or row.get("datetime") or "")[:10]
        if date >= target_date:
            return index
    return None


def _return_between_dates(rows: list[dict[str, Any]], start_date: str, end_date: str) -> float:
    start_row = _row_on_or_after(rows, start_date)
    end_row = _row_on_or_before(rows, end_date)
    if not start_row or not end_row:
        return 0.0
    start = _safe_float(start_row.get("close"))
    end = _safe_float(end_row.get("close"))
    if start <= 0:
        return 0.0
    return end / start - 1.0


def _row_on_or_after(rows: list[dict[str, Any]], target_date: str) -> dict[str, Any] | None:
    for row in rows:
        date = str(row.get("date") or row.get("datetime") or "")[:10]
        if date >= target_date:
            return row
    return None


def _row_on_or_before(rows: list[dict[str, Any]], target_date: str) -> dict[str, Any] | None:
    result = None
    for row in rows:
        date = str(row.get("date") or row.get("datetime") or "")[:10]
        if date <= target_date:
            result = row
    return result


def _safe_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _unique_codes(values) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        code = str(value).strip()
        if not code or code in seen:
            continue
        seen.add(code)
        result.append(code)
    return result
